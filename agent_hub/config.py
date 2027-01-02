"""The user's accounts: how to recognize them, whose projects they own, how to start an agent on them.

The hub itself knows no account, launcher or router profile. They come from config.json.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_hub.store import Agent, HubError

DEFAULT = "personal"
# The folder that tells one account of an agent from another.
FOLDER = {"claude": "CLAUDE_CONFIG_DIR", "pi": "PI_CODING_AGENT_SESSION_DIR"}

# The name ends up in a shell command.
MODEL = re.compile(r"\w[\w./:@-]*")


@dataclass(frozen=True)
class Config:
    accounts: dict[str, dict[str, Any]] = field(default_factory=dict)
    launch: dict[str, str] = field(default_factory=dict)
    projects: list[str] = field(default_factory=list)
    router: dict[str, dict[str, Any]] = field(default_factory=dict)
    voice: dict[str, Any] = field(default_factory=dict)

    def folders(self, kind: str) -> dict[str, Path]:
        return {
            name: Path(rules[kind]).expanduser() for name, rules in self.accounts.items() if rules.get(kind)
        }

    def account(self, kind: str, env: Mapping[str, str]) -> str:
        used = env.get(FOLDER[kind])
        folders = self.folders(kind)
        for name, folder in folders.items():
            if used and Path(used).is_relative_to(folder):
                return name
        return next((name for name in self.accounts if name not in folders), DEFAULT)

    def owner(self, project: str, refs: list[str]) -> str:
        """The account that owns the folder, its repository or a linked one; '' when no rule matches."""
        home = Path(checkout(project))
        for name, rules in self.accounts.items():
            if any(home.is_relative_to(Path(folder).expanduser()) for folder in rules.get("folders", [])):
                return name
        for link in (git(project, "remote", "get-url", "origin"), *refs):
            found = re.search(r"github\.com[:/]+([^/]+)/", link)
            for name, rules in self.accounts.items():
                if found and any(
                    re.fullmatch(known, found[1], re.IGNORECASE) for known in rules.get("owners", [])
                ):
                    return name
        return ""

    def private(self, space: str) -> bool:
        return bool(self.accounts.get(space, {}).get("private"))

    def secret(self, *names: str) -> bool:
        """The work of a private account, or of nobody known while there is a private account."""
        known = [name for name in names if name]
        return any(map(self.private, known or self.accounts))

    def folders_with_code(self) -> list[Path]:
        """The repositories in the project folders, where the user can start a task."""
        roots = [Path(root).expanduser() for root in self.projects]
        return sorted(
            git.parent for root in roots for git in [root / ".git", *root.glob("*/.git")] if git.exists()
        )

    def names(self) -> dict[str, Path]:
        """The repositories by the names on the page. The one nearest to the root has the short name."""
        found: dict[str, Path] = {}
        for path in sorted(self.folders_with_code(), key=lambda path: len(path.parts)):
            found["/".join(path.parts[-3:]) if path.name in found else path.name] = path
        return found

    def closed(self, task: Mapping[str, Any] | sqlite3.Row, agent: Agent) -> bool:
        """What an agent reads goes to its account's model; a private account's tasks stay on that account."""
        return (
            self.private(task["space"])
            and agent.account != task["space"]
            and (not agent.conversation or agent.conversation != task["conversation"])
        )

    def recalls(self, earlier: sqlite3.Row, agent: Agent, space: str) -> bool:
        """The titles of earlier tasks stay in the new task, so all its readers must be able to read those tasks."""
        return not self.closed(earlier, agent) and (
            earlier["space"] == space or not self.private(earlier["space"])
        )

    def launcher(self, kind: str, account: str, router: str) -> str | None:
        """The command that starts this kind of agent on this account with this router profile."""
        base = f"{kind} {account}"
        if router and f"{base} {router}" in self.launch:
            return self.launch[f"{base} {router}"]
        if f"{base} *" in self.launch and MODEL.fullmatch(router):
            return self.launch[f"{base} *"].replace("*", router)
        return self.launch.get(base)

    def key(self, kind: str, account: str, router: str) -> str:
        """The line of launch that started this agent, or the line that its name would have."""
        base = f"{kind} {account}"
        named = f"{base} {router}"
        return named if router and (named in self.launch or f"{base} *" in self.launch) else base

    def setup(self, launch: str, model: str) -> tuple[tuple[str, str, str], str]:
        """The agent and its command for a line of launch, or for that line with a model that the user typed."""
        kind, account, router = [*launch.split(" ", 2), "", ""][:3]
        base = self.launcher(kind, account, router)
        if not base or self.key(kind, account, router) != launch:
            raise HubError(f"config.json has no launch command '{launch}'")
        if not model:
            return (kind, account, router), base
        if not MODEL.fullmatch(model):
            raise HubError(f"'{model}' is not the name of a model")
        # For Pi, the model is the router: a line for it takes the place of this one.
        named = self.launcher(kind, account, model) if kind == "pi" or not router else base
        if named and named not in (base, self.launcher(kind, account, "")):
            return (kind, account, model), named
        return (kind, account, model if kind == "pi" else router), f"{base} --model {model}"


def ask_git(project: str, *args: str) -> str | None:
    """None if git failed: that is not the same as an empty answer."""
    try:
        done = subprocess.run(
            ["git", "-C", project, *args], check=False, capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def git(project: str, *args: str) -> str:
    return ask_git(project, *args) or ""


def checkout(project: str) -> str:
    """The main checkout, which is still there when a task's worktree is gone."""
    common = git(project, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return str(Path(common).parent) if common.endswith("/.git") else project


def left(checkout: str, folder: str, branch: str, merged: bool) -> list[tuple[str, bool]]:
    """What an agent left in git: a text for the user, and if this is in order. It only reads.

    merged: the pull requests are merged. After a squash, git alone does not see that.
    """
    side, there = folder != checkout, Path(folder).is_dir()
    name = "/".join(Path(folder).parts[-2:]) if side else Path(folder).name
    if not git(folder if there else checkout, "rev-parse", "--git-dir"):
        return []  # no repository

    def many(number: int | str, what: str) -> str:
        return f"{number} {what}{'' if str(number) == '1' else 's'}"

    facts: list[tuple[str, bool]] = []
    if there:
        status = ask_git(folder, "status", "--porcelain")
        if status is None:
            facts.append((f"git does not answer in {name}", False))
        elif status:
            facts.append((f"{many(len(status.splitlines()), 'file')} not committed in {name}", False))
        else:
            facts.append((f"No uncommitted files in {name}", True))
    elif side:
        facts.append((f"Worktree {name} is removed", True))
    main = git(checkout, "symbolic-ref", "--short", "refs/remotes/origin/HEAD") or next(
        (name for name in ("main", "master") if git(checkout, "rev-parse", "--verify", "--quiet", name)), ""
    )
    if not branch or branch == main.split("/", 1)[-1]:
        if there and git(checkout, "remote"):
            new = ask_git(folder, "rev-list", "--count", "HEAD", "--not", "--remotes")
            if new != "0":
                facts.append((f"{many(new or 'Some', 'commit')} in {name} not pushed", False))
        return facts
    ref = f"refs/heads/{branch}"
    known = ask_git(checkout, "for-each-ref", "--format=%(refname)", ref)
    if known == "":
        return [*facts, (f"Branch {branch} is removed", True)]
    if known and (merged or main and git(checkout, "rev-list", "--count", f"{main}..{ref}") == "0"):
        return [*facts, (f"Branch {branch} is merged, but not removed", False)]
    new = ask_git(checkout, "rev-list", "--count", ref, "--not", "--remotes", *([main] if main else []))
    if new == "0":
        return [*facts, (f"Branch {branch} is pushed", True)]
    return [*facts, (f"{many(new or 'Some', 'commit')} of {branch} not pushed", False)]


def load() -> Config:
    path = Path(os.environ.get("AGENT_HUB_CONFIG") or Path.home() / ".config/agent-hub/config.json")
    try:
        raw = json.loads(path.read_text())
        accounts, launch, projects = raw.get("accounts", {}), raw.get("launch", {}), raw.get("projects", [])
        if not all(isinstance(rules, dict) for rules in accounts.values()) or not all(
            isinstance(command, str) for command in launch.values()
        ):
            raise ValueError("accounts holds objects and launch holds commands")
        router, voice = raw.get("router", {}), raw.get("voice", {})
        if not all(
            isinstance(one, dict)
            and "command" in one
            and all(isinstance(one.get(key, ""), str) for key in ("command", "continue", "folder"))
            for one in router.values()
        ):
            raise ValueError("router holds texts for each account: command, continue and folder")
        if (
            not isinstance(voice.get("command", ""), str)
            or not isinstance(voice.get("correct", True), bool)
            or not isinstance(voice.get("terms", []), list)
            or not all(isinstance(term, str) for term in voice.get("terms", []))
        ):
            raise ValueError("voice holds a command, a list of terms, and correct: true or false")
        for rules in accounts.values():
            for owner in rules.get("owners", []):
                re.compile(owner)
    except FileNotFoundError:
        return Config()
    except (OSError, ValueError, AttributeError, TypeError, re.error) as error:
        raise HubError(f"cannot use {path}: {error}") from error
    return Config(accounts, launch, projects, router, voice)
