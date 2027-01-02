"""Connects the hub to Claude Code, Pi and the shell. Running it again changes nothing."""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

from agent_hub.config import Config
from agent_hub.store import HubError

COMMAND = '"$HOME/.local/bin/agent-hub" claude-hook'
EVENTS = ("SessionStart", "UserPromptSubmit", "Stop", "StopFailure")
# Claude Code asks before it opens a file outside the project. The images of the user are there.
READS = "Read(~/.local/state/agent-hub/files/**)"


def with_hooks(settings: dict[str, Any]) -> dict[str, Any]:
    settings = json.loads(json.dumps(settings))
    hook = {
        "type": "command",
        "command": COMMAND,
        "asyncRewake": True,
        "rewakeSummary": "agent-hub",
        "timeout": 2000000,
    }
    for event in EVENTS:
        groups = settings.setdefault("hooks", {}).setdefault(event, [])
        if not any(child.get("command") == COMMAND for group in groups for child in group.get("hooks", [])):
            groups.append({"hooks": [hook]})
    allowed = settings.setdefault("permissions", {}).setdefault("allow", [])
    if READS not in allowed:
        allowed.append(READS)
    return settings


def add_hooks(path: Path) -> None:
    text = path.read_text() if path.exists() else "{}"
    settings = json.loads(text)
    changed = with_hooks(settings)
    if changed == settings:
        return print(f"unchanged {path}")
    if path.exists():
        shutil.copy2(path, path.with_name(f"{path.name}.bak-agent-hub-{time.strftime('%Y%m%d%H%M%S')}"))
    fresh = path.with_name(path.name + ".agent-hub")
    fresh.write_text(json.dumps(changed, ensure_ascii=False, indent=2) + "\n")
    os.chmod(fresh, path.stat().st_mode & 0o777 if path.exists() else 0o600)
    fresh.replace(path)
    print(f"hooks     {path}")


def link(path: Path, target: Path) -> None:
    if path.is_symlink() and path.resolve() == target.resolve():
        return print(f"unchanged {path}")
    if path.exists() or path.is_symlink():
        raise HubError(f"{path} exists and is not ours; move it away first")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)
    print(f"linked    {path}")


def install(launcher: Path, accounts: Config) -> None:
    home, root = Path.home(), launcher.parents[1]
    link(home / ".local/bin/agent-hub", launcher)
    skill = root / "skills/agent-hub"
    for folder in (home / ".claude", *accounts.folders("claude").values()):
        if folder.is_dir():
            add_hooks(folder / "settings.json")
            if not (folder / "skills").is_symlink():
                link(folder / "skills/agent-hub", skill)
    if (home / ".pi/agent").is_dir():
        link(home / ".pi/agent/extensions/agent-hub", root / "pi")
        link(home / ".agents/skills/agent-hub", skill)
    print("\nagterm: add this line to ~/.config/agterm/hooks.conf, then run agtermctl hooks reload")
    print('  on status [ ! -x "$HOME/.local/bin/agent-hub" ] || "$HOME/.local/bin/agent-hub" on-status')
