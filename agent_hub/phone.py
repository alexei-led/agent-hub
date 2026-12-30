"""The way to a page on a paired iPhone: Tailscale, an SSH server of this Mac, then a port on 127.0.0.1.

agterm on the iPhone opens a localhost page through its SSH connection. If the SSH server refuses to forward, the
terminals operate there, but no page does.
"""

from __future__ import annotations

import getpass
import json
import re
import shlex
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_hub import log, term
from agent_hub.store import HubError

SSHD, CONFIG = "/usr/sbin/sshd", "/etc/ssh/sshd_config"
TAILSCALE = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
LISTENER = re.compile(r"^\s*(\d+) sshd: (/.+?) \[listener\]", re.MULTILINE)
PAGES = ("localhost:*", "127.0.0.1:*", "[::1]:*")
MARK = "# agent-hub phone: a paired iPhone can open the localhost pages of this Mac"

KEY = re.compile(r"(ssh-ed25519|ssh-rsa|ecdsa-sha2-[\w-]+) [A-Za-z0-9+/]+={0,3}")

Policy = dict[str, list[str]]


def output(*args: str) -> str:
    """What a command prints, or nothing if it is missing or fails."""
    try:
        return subprocess.run(args, check=True, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def paired() -> bool:
    path, *words = term.command("phone", "list", "--json")
    return output(path, *words[:3]).strip() not in ("", "[]")  # this command refuses --socket


def policy(argv: list[str]) -> Policy:
    """The settings that sshd uses with these arguments. It needs a host key, and only root can read the real ones."""
    with TemporaryDirectory() as folder:
        key = f"{folder}/key"
        output("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
        who = f"user={getpass.getuser()},host=localhost,addr=127.0.0.1"
        try:
            done = subprocess.run(
                [*argv, "-T", "-h", key, "-C", who], check=False, capture_output=True, text=True, timeout=10
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise HubError(f"cannot read the settings of the SSH server: {error}") from error
    if done.returncode:
        raise HubError(f"cannot read the settings of the SSH server: {done.stderr.strip()[-300:]}")
    found: Policy = {}
    for line in done.stdout.splitlines():
        name, *values = line.split()
        found.setdefault(name.lower(), []).extend(values)
    return found


def opens(rules: Policy) -> bool:
    """Whether a phone reaches each port of 127.0.0.1."""
    targets = rules.get("permitopen", ["any"])
    return (
        rules.get("disableforwarding") != ["yes"]
        and rules.get("allowtcpforwarding", ["yes"])[0] in ("yes", "all", "local")
        and ("any" in targets or set(PAGES) <= set(targets))
    )


def block(rules: Policy) -> str:
    """Lines for the top of the file, because sshd uses the first value that it finds."""
    closed = rules.get("disableforwarding") == ["yes"]
    remote = not closed and rules.get("allowtcpforwarding") == ["remote"]
    others = [one for one in rules.get("permitopen", []) if one not in ("any", "none")]
    kept = [one for one in others if one.rpartition(":")[0] not in ("localhost", "127.0.0.1", "[::1]")]
    lines = [
        MARK,
        "DisableForwarding no",
        f"AllowTcpForwarding {'yes' if remote else 'local'}",
        f"PermitOpen {' '.join([*PAGES, *kept])}",
    ]
    if closed:  # DisableForwarding closed these too, and they stay closed
        lines += [
            "AllowStreamLocalForwarding no",
            "AllowAgentForwarding no",
            "X11Forwarding no",
            "GatewayPorts no",
        ]
    return "\n".join(lines) + "\n\n"


@dataclass(frozen=True)
class Server:
    argv: list[str]
    port: int
    pid: int  # 0: launchd starts one for each connection
    tailscale: bool

    @property
    def config(self) -> str:
        return self.argv[self.argv.index("-f") + 1] if "-f" in self.argv else CONFIG

    def reading(self, config: str) -> list[str]:
        if "-f" not in self.argv:
            return [*self.argv, "-f", config]
        at = self.argv.index("-f") + 1
        return [*self.argv[:at], config, *self.argv[at + 1 :]]


def served() -> int:
    """The port of this Mac to which `tailscale serve` sends SSH, or 0."""
    try:
        rules = json.loads(
            output(shutil.which("tailscale") or TAILSCALE, "serve", "status", "--json") or "{}"
        )
    except ValueError:
        return 0
    target = ((rules.get("TCP") or {}).get("22") or {}).get("TCPForward", "")
    host, _, port = target.rpartition(":")
    return int(port) if host in ("127.0.0.1", "localhost") else 0


def server() -> Server:
    """The SSH server behind port 22, the port that an iPhone uses."""
    through = served()
    port = through or 22
    for pid, command in LISTENER.findall(output("ps", "-axwwo", "pid=,args=")):
        argv = shlex.split(command)
        if str(port) in policy(argv).get("port", []):
            return Server(argv, port, int(pid), bool(through))
    with socket.socket() as probe:
        probe.settimeout(2)
        if port != 22 or probe.connect_ex(("127.0.0.1", port)):
            raise HubError(f"no SSH server answers on port {port} of this Mac; turn on Remote Login")
    return Server([SSHD], port, 0, bool(through))


def allow(found: Server) -> None:
    """Changes the file only if sshd reads the new one and then lets the pages through."""
    try:
        old = Path(found.config).read_text()
    except OSError as error:
        raise HubError(f"cannot read {found.config}: {error}") from error
    with TemporaryDirectory() as folder:
        new = Path(folder) / "sshd_config"
        new.write_text(block(policy(found.argv)) + old)
        if not opens(policy(found.reading(str(new)))):
            raise HubError(
                f"a Match block or an option of sshd closes the pages; correct {found.config} yourself"
            )
        backup = f"{found.config}.{time.strftime('%Y%m%d-%H%M%S')}"
        steps = [["cp", "-p", found.config, backup], ["cp", str(new), found.config]]
        if found.pid:
            steps.append(["kill", "-HUP", str(found.pid)])  # it reads the file again; open connections stay
        print(
            f"This changes {found.config} and keeps the old file as {backup}. macOS asks for your password."
        )
        for step in steps:
            if subprocess.run(["sudo", *step], check=False).returncode:
                raise HubError(f"this did not succeed: sudo {shlex.join(step)}")


def admit(text: str, launcher: Path) -> int:
    """Lets a shortcut of the iPhone in, for one command. sshd then ignores what the shortcut wants to run."""
    key = KEY.match(text.strip())
    if not key:
        raise HubError("this is not a public SSH key: it starts with ssh-ed25519, ssh-rsa or ecdsa-sha2")
    names = policy(server().argv).get("authorizedkeysfile", [".ssh/authorized_keys"])
    path = Path.home() / names[0].replace("%h", str(Path.home())).replace("%u", getpass.getuser())
    old = path.read_text() if path.exists() else ""
    if key[0] in old:
        raise HubError(f"{path} has this key already: remove its line first")
    path.parent.mkdir(exist_ok=True, mode=0o700)
    command = shlex.join([str(launcher), "add"])
    line = f'restrict,command="{command}" {key[0]} agent-hub-iphone\n'
    log.append(path, ("" if not old or old.endswith("\n") else "\n") + line)
    print(
        f"This key can only put drafts on the page. To stop it, remove the line agent-hub-iphone in {path}."
    )
    return 0


def report(change: bool) -> int:
    found = server()
    way = "through Tailscale" if found.tailscale else "directly"
    print(
        f"An iPhone comes {way} to the SSH server on port {found.port}, with the settings in {found.config}."
    )
    if opens(policy(found.argv)):
        print("It can open the pages of this Mac on each localhost port.")
        return 0
    if not change:
        print(
            "This server does not let it open each localhost page. To correct this, type: agent-hub phone --allow"
        )
        return 1
    allow(found)
    print("Done. Close agterm on the iPhone and open it again.")
    return 0
