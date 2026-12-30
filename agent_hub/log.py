"""What the hub did, for the diagnosis of a fault: JSON Lines, one file for each day, next to the database.

A line has only numbers, codes and times. It never has the text of a task, a question or an answer, and no name
of a project. A write must not stop the work of the hub, so it gives up without a word.
"""

from __future__ import annotations

import json
import os
import re
import time
import traceback
from contextlib import suppress
from pathlib import Path
from typing import Any

from agent_hub import __version__

DAYS, SCREEN_DAYS = 14, 7
CODE = re.compile(r"[\w.:-]{0,60}", re.ASCII)  # no spaces and no slashes: no text and no paths
OWN = Path(__file__).parent

by = "command"  # this process: command, hook, status or server
repeats: dict[tuple[str, str, str], tuple[float, int]] = {}  # when a line was written, and how many were not


def home() -> Path:
    return Path(os.environ.get("AGENT_HUB_HOME") or Path.home() / ".local/state/agent-hub")


def write(what: str, why: str = "", task: int = 0, q: int = 0, every: float = 0, **more: Any) -> None:
    """q is the message id of the question. every: a loop must not fill the disk with one fault."""
    now = time.time()
    if every:
        key = (what, why, str(more.get("where") or more.get("call") or ""))
        at, left_out = repeats.get(key, (0, 0))
        if now - at < every:
            repeats[key] = (at, left_out + 1)
            return
        repeats[key] = (now, 0)
        if left_out:
            more["again"] = left_out
    line = {"at": round(now, 3), "v": __version__, "by": by, "pid": os.getpid(), "what": what}
    more = {"why": why, "task": task, "q": q, **more}
    for name, value in more.items():
        if value and (isinstance(value, (int, float)) or isinstance(value, str) and CODE.fullmatch(value)):
            line[name] = value
    try:
        path = home() / "log" / time.strftime("%Y-%m-%d.jsonl", time.localtime(now))
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            prune(path.parent, DAYS)
            prune(home() / "screens", SCREEN_DAYS)
        append(path, json.dumps(line) + "\n")
    except OSError:
        pass


def failed(what: str, error: BaseException, task: int = 0, **more: Any) -> None:
    """The type of the error and the line of the hub where it started. The message can have text, so it stays out."""
    frames = [
        frame for frame in traceback.extract_tb(error.__traceback__) if Path(frame.filename).parent == OWN
    ]
    if frames:
        more["where"] = f"{Path(frames[-1].filename).name}:{frames[-1].lineno}"
    if isinstance(error, OSError):
        more["errno"] = error.errno or 0
    write(what, type(error).__name__, task=task, every=60, **more)


def read() -> list[dict[str, Any]]:
    """All lines, the oldest first. A line that was cut off does not count."""
    lines = []
    for path in sorted((home() / "log").glob("*.jsonl")):
        try:
            texts = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for text in texts:
            try:
                line = json.loads(text)
                if isinstance(line["at"], (int, float)) and isinstance(line["what"], str):
                    lines.append(line)
            except (ValueError, KeyError, TypeError):
                continue
    return sorted(lines, key=lambda line: line["at"])


def keep_screen(text: str, task: int) -> str:
    """The one private text that the hub keeps: the terminal in which it could not type. Returns the file name."""
    name = f"{time.strftime('%Y%m%d-%H%M%S')}-task{task}.txt"
    try:
        folder = home() / "screens"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        prune(folder, SCREEN_DAYS)
        append(folder / name, text)
    except OSError:
        return ""
    return name


def append(path: Path, text: str) -> None:
    """One write for each line, so that lines of different processes do not mix."""
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, text.encode(errors="replace"))
    finally:
        os.close(fd)


def prune(folder: Path, days: int) -> None:
    for path in folder.glob("*"):
        with suppress(OSError):  # a different process can be faster
            if time.time() - path.stat().st_mtime > days * 86400:
                path.unlink()
