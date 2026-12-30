"""agterm: its tree, its screens and its status marks."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from agent_hub import log

BUNDLED = "/Applications/agterm.app/Contents/MacOS/agtermctl"
CHROME = re.compile(r"^[✻✽✶✳✢·*] .+ for \d+")
# A command such as /reload-plugins does not answer the question above it.
NEWER_TURN = re.compile(r"^(⏺|[❯>] [^\s/])")
INPUT = re.compile(r"^ ?─{3}[^\n]*\n ?[❯>](.*?)^ ?─{3}", re.MULTILINE | re.DOTALL)
DELETE = "\x7f"


class TerminalError(Exception):
    """agterm refused or cannot be reached."""


def command(*args: str) -> list[str]:
    path = os.environ.get("AGTERMCTL") or shutil.which("agtermctl") or BUNDLED
    socket = os.environ.get("AGT_SOCKET") or os.environ.get("AGTERM_SOCKET")
    return [path, *args, *(["--socket", socket] if socket else [])]


def events() -> subprocess.Popen[str]:
    """One line of JSON for each change in agterm, until agterm goes."""
    try:
        return subprocess.Popen(
            command("events", "--json"), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
        )
    except OSError as error:
        raise TerminalError(str(error)) from error


def ctl(*args: str, text: str | None = None) -> str:
    # For the log, only the words of the command: its other arguments can have text.
    call, started = ".".join(args[: 2 if args[0] == "session" else 1]), time.time()
    try:
        done = subprocess.run(
            command(*args),
            check=False,
            capture_output=True,
            input=text,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        log.write("agterm.error", type(error).__name__, call=call, every=60)
        raise TerminalError(str(error)) from error
    if (spent := time.time() - started) > 1:
        log.write("agterm.slow", call=call, ms=int(spent * 1000), every=60)
    if done.returncode:
        log.write("agterm.error", "exit", call=call, code=done.returncode, every=60)
        raise TerminalError(done.stderr.strip() or f"agtermctl exited {done.returncode}")
    return done.stdout


def sessions() -> dict[str, dict[str, Any]]:
    def walk(node: Any, workspace: str) -> Iterator[tuple[str, dict[str, Any]]]:
        if isinstance(node, list):
            for item in node:
                yield from walk(item, workspace)
        elif isinstance(node, dict):
            for item in node.get("workspaces", []):
                for session in item.get("sessions", []):
                    yield (
                        session["id"],
                        {**session, "workspace": item.get("name", ""), "workspace_id": item.get("id", "")},
                    )
            for key, value in node.items():
                if key != "workspaces":
                    yield from walk(value, workspace)

    return dict(walk(json.loads(ctl("tree", "--json")), ""))


def agent(node: dict[str, Any]) -> str:
    """claude or pi, if it runs in the main pane of the session, also behind a launcher."""
    names = {Path(part).name for part in (node.get("foreground") or [])[:2]}
    return next((kind for kind in ("claude", "pi") if kind in names), "")


def open_session(command: str, title: str, folder: str, workspace: str, name: str = "") -> str:
    """workspace is an id. name is a workspace that agterm creates when it does not exist."""
    # Launchers can be functions of an interactive zsh.
    return ctl(
        "session",
        "new",
        "--no-select",
        "--name",
        title,
        "--cwd",
        folder,
        *(["--workspace", workspace] if workspace else []),
        *([f"--workspace-name={name}", "--create-workspace"] if name else []),
        "--command",
        shlex.join(["/bin/zsh", "-lic", command]),
    ).strip()


def screen(session: str) -> str:
    return ctl("session", "text", "--target", session, "--lines", "60")


def decides(steps: str) -> bool:
    """The first open step of a status line is a decision: ① ✅ Built → ② ❓ Merge → ③ ⏳ Release."""
    return next((step for step in re.findall("[✅❓⏳]", steps) if step != "✅"), "") == "❓"


def asks(words: str) -> bool:
    """The last words of an agent ask the user something."""
    status = words.rfind("①")
    return words.rstrip(" \n*_").endswith("?") or (status >= 0 and decides(words[status:]))


def question_on(text: str) -> str | None:
    """The question a finished agent left on its screen, with the lines above it, or None.

    An answer ends either with a status line whose next step is a decision (① ✅ Built → ② ❓ Merge)
    or, in Claude Code, with a question right above the "Brewed for 58s" line.
    """
    lines = [line.strip(" \t│┃") for line in text.splitlines()]
    end = None
    starts = [i for i, line in enumerate(lines) if line.startswith("①")]
    if starts:
        stop = starts[-1]
        while stop < len(lines) and lines[stop]:
            stop += 1
        newer = any(NEWER_TURN.match(line) for line in lines[stop:])
        if not newer and decides(" ".join(lines[starts[-1] : stop])):
            end = stop
    marks = [i for i, line in enumerate(lines) if CHROME.match(line)]
    if end is None and marks:
        said = [i for i in range(marks[-1]) if lines[i]]
        newer = any(NEWER_TURN.match(line) for line in lines[marks[-1] :])
        if said and not newer and lines[said[-1]].endswith("?"):
            end = said[-1] + 1
    if end is None:
        return None
    begin = max(end - 18, 0)
    for i in range(begin, end):
        if lines[i].startswith("⏺"):
            begin = i
    return "\n".join(lines[begin:end]).strip("⏺ \n")


def typed(text: str) -> str | None:
    """What stands in the input of Claude Code or Pi, or None when a dialog covers it."""
    found = INPUT.findall(text)
    return found[-1].strip() if found else None


def dialog(text: str) -> str:
    """What covers the input, for example a permission prompt, or nothing."""
    if typed(text) is not None:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip(" ╌")]
    borders = [i for i, line in enumerate(lines) if line.startswith("───")]
    shown = lines[borders[-1] + 1 if borders else 0 :]
    choice = next((i for i, line in enumerate(shown) if re.match(r"[❯>] ?\d+\.", line)), None)
    return "\n".join(shown[:choice][-20:]) or "The terminal is empty."


def enter(session: str, pane: str, message: str, tries: int = 100) -> str:
    """Type the message into Claude Code and send it. Returns why it could not, or nothing.

    Claude Code tells the agent that text from a hook is not from the user, thus no approval.
    """
    where = ("--target", session, "--pane-id", pane)

    def keys(text: str) -> None:
        ctl("session", "type", "--stdin", *where, text=text)

    def until(ready: Callable[[str | None], bool], tries: int) -> str | None:
        while True:
            now, tries = typed(ctl("session", "text", "--lines", "60", *where)), tries - 1
            if ready(now) or not tries:
                return now
            time.sleep(0.1)

    # Line by line, because Claude Code takes many characters at once for a paste.
    first, *lines = "".join(c if c == "\n" or c.isprintable() else " " for c in message).split("\n")
    before = until(lambda now: now is not None, tries)  # a new session starts slowly
    # A draft, a dialog and the normal mode of vim differ from a free input only in what a key does.
    # The grey example in a free input looks like a draft.
    keys(first[0])
    if (now := until(lambda now: now != before, 10)) != first[0]:
        keys(DELETE)
        return "dialog" if before is None else "no_echo" if now == before else "draft"
    keys(first[1:])
    for line in lines:
        keys(" \\")
        keys("\n")
        keys(line or " ")
    keys(" ")  # closes the list of files that a word with @ opens
    keys("\n")
    return ""


def keep(session: str, pane: str, task: int) -> str:
    """Keep the screen of a terminal in which typing failed. Returns the name of the file, or nothing."""
    try:
        text = ctl("session", "text", "--lines", "60", "--target", session, "--pane-id", pane)
    except TerminalError:
        return ""
    return log.keep_screen(text, task)


def mark_blocked(session: str) -> None:
    ctl("session", "status", "blocked", "--target", session)
