"""agterm: its tree, its screens and its status marks."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from typing import Any

BUNDLED = "/Applications/agterm.app/Contents/MacOS/agtermctl"
CHROME = re.compile(r"^[✻✽✶✳✢·*] .+ for \d+")
NEWER_TURN = re.compile(r"^(⏺|[❯>] \S)")


class TerminalError(Exception):
    """agterm refused or cannot be reached."""


def ctl(*args: str) -> str:
    command = os.environ.get("AGTERMCTL") or shutil.which("agtermctl") or BUNDLED
    socket = os.environ.get("AGT_SOCKET") or os.environ.get("AGTERM_SOCKET")
    try:
        done = subprocess.run(
            [command, *args, *(["--socket", socket] if socket else [])],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise TerminalError(str(error)) from error
    if done.returncode:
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


def screen(session: str) -> str:
    return ctl("session", "text", "--target", session, "--lines", "60")


def question_on(text: str) -> str | None:
    """The question a finished agent left on its screen, with the lines above it, or None.

    An answer ends either with a status line that has a pending decision (① ✅ Built → ② ❓ Merge)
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
        if not newer and "❓" in " ".join(lines[starts[-1] : stop]):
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


def mark_blocked(session: str) -> None:
    ctl("session", "status", "blocked", "--target", session)
