"""Speech to text on this Mac. The models of tinyasr are a separate download, and a different program can do it."""

from __future__ import annotations

import gzip
import hashlib
import shlex
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_hub import config, log
from agent_hub.store import HubError

SOURCE = "https://raw.githubusercontent.com/dkaraush/tinyasr/c2e03f26442ab2e4b9e14c3919a85eede2f86d84"
PARTS = {
    "web/tinyasr.wasm": "feaf674f85b66ff80243397f3c10f103d5eef92ffae277490601ea45af2eb0e7",
    "models/en-ru-uk.tzf.gz": "5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53",
    "models/silero_vad.onnx.gz": "4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13",
    "models/tinylid.bin.gz": "3c5a84e8ef21c8245f07a9fe1f3ea2c0bf1366b2a2db7ecc26668d491ecf8e79",
    "models/tinypar.tpar.gz": "e8b35212b43fd673de7fd86ced813fe44a2b126132a52b1c394d227e04917f4c",
}
TERMS = [
    "worktree",
    "cleanup",
    "merge",
    "hook",
    "pull-request",
    "release",
    "branch",
    "commit",
    "code-review",
    "GitHub",
    "Claude",
    "Codex",
    "agterm",
    "endpoint",
    "retry",
    "deploy",
    "backlog",
    "refactoring",
    "frontend",
    "backend",
]
SECONDS = 180
# A login shell: the server of agterm and an SSH command do not have the PATH of the user.
SHELL = ("/bin/zsh", "-lc")


def folder() -> Path:
    return log.home() / "voice"


def installed() -> bool:
    return all((folder() / Path(part).name.replace(".gz", "")).is_file() for part in PARTS)


def install() -> None:
    """All files or none: a part that is not the known one must not run."""
    if not shutil.which("node"):
        raise HubError("speech to text needs Node.js: brew install node")
    folder().parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with TemporaryDirectory(dir=folder().parent) as place:
        for part, known in PARTS.items():
            print(f"download  {part}")
            file = Path(place) / Path(part).name
            done = subprocess.run(
                ["curl", "-fsSL", "--retry", "3", "-o", str(file), f"{SOURCE}/{part}"], check=False
            )
            if done.returncode:
                raise HubError(f"cannot download {part}")
            data = file.read_bytes()
            if hashlib.sha256(data).hexdigest() != known:
                raise HubError(f"{part} is not the file that this version knows")
            file.unlink()
            name = file.name.replace(".gz", "")
            (Path(place) / name).write_bytes(gzip.decompress(data) if part.endswith(".gz") else data)
        folder().mkdir(exist_ok=True, mode=0o700)
        for file in Path(place).iterdir():
            file.replace(folder() / file.name)


def text(sound: Path) -> str:
    """The words in a sound file."""
    settings = config.load().voice
    command = settings.get("command", "")
    if not command:
        if not installed():
            raise HubError("speech to text is not installed: type agent-hub voice --install")
        terms = settings.get("terms", TERMS)
        command = shlex.join(
            ["node", str(Path(__file__).with_name("voice.mjs")), str(folder()), "\n".join(terms)]
        )
    try:
        done = subprocess.run(
            [*SHELL, f'{command} "$1"', "voice", str(sound)],
            check=False,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        log.failed("voice.error", error)
        raise HubError(f"speech to text does not work: {type(error).__name__}") from error
    if done.returncode:
        log.write("voice.error", "exit", code=done.returncode)
        raise HubError((done.stderr.strip().splitlines() or ["speech to text does not work"])[-1][:300])
    if not done.stdout.strip():
        raise HubError("no speech in the sound")
    return done.stdout.strip()
