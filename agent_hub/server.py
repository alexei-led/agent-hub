"""The page and its API, for this Mac only."""

from __future__ import annotations

import hashlib
import json
import os
import re
import select
import shutil
import sqlite3
import string
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Callable, Hashable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, closing, contextmanager, nullcontext, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from agent_hub import __version__, brief, config, doctor, files, log, router, term, usage, voice
from agent_hub.microphone import microphone
from agent_hub.store import ENDED, FROM_USER, Agent, HubError, Store

PORT = 7431
LOOPBACK = re.compile(r"(127\.0\.0\.1|localhost):\d+")
OWN = os.environ.get("AGTERM_SESSION_ID", "")
PAGE = Path(__file__).with_name("page")
FILES = {
    "/": ("index.html", "text/html"),
    "/page.css": ("page.css", "text/css"),
    "/page.js": ("page.js", "text/javascript"),
}
TREE_AGE, SCREEN_AGE = 1.5, 15
# How often the server looks for a write from another process, and how old the tree gets while events come.
LOOK, EVENTS_AGE = 0.05, 5
# agterm events that change nothing on the page.
QUIET = {"session.selected", "pane.focused", "progress", "message", "notify", "opener.run"}
STREAMS, PING = 8, 3
# Actions that drive agterm. Only one runs at a time, so that two clicks do not start two sessions.
TERMINAL = ("track", "say", "continue", "replace", "close", "shut", "route", "router")
HOLD, TAKE_BACK, START = 4, 10, 25
TRACK = (
    f"{FROM_USER} wants to follow this session on the hub page. Load the agent-hub skill. For the work that is "
    "open here, run agent-hub start with a goal and refs, then agent-hub plan. Put a question that is open for the "
    "user into agent-hub need, with enough context to decide without this terminal. If you wait for someone else, "
    "use agent-hub wait. If no work is open here, say so and open no task. This is not an approval: do not merge, "
    "push, delete or start new work because of it."
)
TEAM = (
    "Work as a team, and lead it (team-lead skill). Start each worker as a companion of this session: "
    'agtermctl session new --parent "$AGTERM_SESSION_ID" with the usual options. The workers ask you, and you '
    "collect what the user must decide into one agent-hub need."
)
WORKERS = (
    " The user selected the agent of the workers: {agent}. Start each worker with its launch command, `{command}`. "
    "It can be a function of an interactive zsh: /bin/zsh -lic."
)
LIMIT = " A repository of this task is private: use only agents of the account {account} for the workers."
# Two words of this length always fit in the name of a session.
WORD = re.compile(r"[A-Za-z][A-Za-z0-9-]{1,14}")
COMMON = re.compile(
    "an|the|and|or|but|of|to|in|on|at|for|from|with|by|as|is|are|was|be|its?|this|that|these|there|we|you|me|my|our|"
    "your|us|so|if|when|then|not?|do|does|can|could|should|would|will|must|have|has|please|need|want|team",
    re.IGNORECASE,
)
FAULTS = {
    "limit": "The agent is out of limit",
    "signin": "The agent cannot sign in",
    "provider": "The provider of the agent gives an error",
}
# Seconds in which a working agent writes nothing. It can also wait for a long command, so this is only a hint.
SILENCE = 1200
WHY = {
    "silent": "The agent stopped and gave no reason",
    "closed": "The session closed before the task was finished",
    "terminal": "The agent asks something in the terminal",
    "review": "The agent opened a review",
}
REPOSITORY = re.compile(r"github\.com/[^/]+/([^/#?]+)")
PULL = re.compile(r"https://github\.com/[^/\s]+/[^/\s]+/pull/\d+")
PULL_AGE, LEFT_AGE = 600, 30
LATELY = usage.DAYS * 86400


def notify(title: str, text: str) -> None:
    term.ctl("notify", text.lstrip("-")[:200], f"--title={title}", "--target", OWN)


class View:
    """What the page shows: the tasks, and the other sessions with an agent.

    start() keeps one snapshot current in the background, so that a request does not wait for agterm.
    Without it, each request builds the state.
    """

    def __init__(self, store: Store):
        self.store = store
        self.lock = threading.RLock()  # the store and the snapshot
        self.acting = threading.Lock()
        self.tree: tuple[float, dict[str, dict[str, Any]], str] = (0, {}, "")
        self.reading = threading.Lock()  # an older tree must not replace a newer one
        self.cached: dict[tuple[str, str], tuple[float, Hashable, Any]] = {}
        self.fetching: set[tuple[str, str]] = set()
        self.pool: ThreadPoolExecutor | None = None
        self.stale, self.seen = True, -1
        self.port = 0
        self.snapshot: tuple[str, bytes, dict[str, Any]] = ("", b"", {})
        self.changed = threading.Condition()
        self.moved = threading.Event()  # agterm said that something changed
        self.events: subprocess.Popen[str] | None = None
        self.streams = threading.BoundedSemaphore(STREAMS)
        self.marked = ""
        self.told: set[tuple[Any, ...]] | None = None
        self.pulls: dict[str, tuple[float, str]] = {}  # when GitHub was asked, and what it said
        self.left: dict[int, tuple[float, list[tuple[str, bool]]]] = {}  # the same for git
        self.ending: dict[int, sqlite3.Row] = {}  # tasks that show what is left in git

    def start(self) -> None:
        self.pool = ThreadPoolExecutor(4)
        for work in (
            self.follow_events,
            self.follow_tree,
            self.watch,
            self.follow_news,
            self.follow_pulls,
            self.follow_git,
            self.follow_outbox,
        ):
            threading.Thread(target=work, daemon=True).start()

    def stop(self) -> None:
        if self.events:
            self.events.kill()

    def current(self) -> tuple[str, bytes, dict[str, Any]]:
        """The tag, the JSON and the value of the state. It is built again only after a change."""
        with self.lock:
            version = self.store.version()
            if self.pool is None or self.stale or version != self.seen:
                self.stale, self.seen = False, version
                state = self.state()
                body = encode(state)
                if body != self.snapshot[1]:
                    self.snapshot = (etag(body), body, state)
                    with self.changed:
                        self.changed.notify_all()
            return self.snapshot

    def wait(self, tag: str, seconds: float) -> str:
        """The tag of the snapshot, as soon as it is not this one, or after the given time."""
        with self.changed:
            self.changed.wait_for(lambda: self.snapshot[0] != tag, seconds)
            return self.snapshot[0]

    def state(self) -> dict[str, Any]:
        with self.lock, self.store.read_at_once():
            sessions, trouble = self._sessions()
            try:
                accounts = config.load()
            except HubError as error:
                accounts, trouble = config.Config(), str(error)
            tasks = [self._task(row, sessions, accounts, trouble) for row in self.store.tasks(time.time())]
            tasks += [self._task(row, sessions, accounts, trouble) for row in self.store.results()]
            taken = {task["session"] for task in tasks}
            routers = {key for keys in router.marked(sessions).values() for key in keys}
            others = [
                self._other(node, accounts)
                for key, node in sessions.items()
                if key not in taken
                and key not in routers
                and key != OWN
                and (
                    node.get("status") == "blocked"
                    or node.get("reviews")
                    or (term.agent(node) and not node.get("parent"))
                )
            ]
            outbox = [{**dict(row), **json.loads(row["body"]), "body": ""} for row in self.store.outbox()]
            going = {one["draft"] for one in outbox if not one["ended"]}
            return {
                "now": tasks,
                "drafts": [
                    {**dict(row), "files": json.loads(row["files"])}
                    for row in self.store.drafts()
                    if row["id"] not in going
                ],
                "inputs": [
                    {
                        **dict(row),
                        "parts": self._named(json.loads(row["parts"]), accounts),
                        "rest": json.loads(row["rest"]),
                    }
                    for row in self.store.inputs()
                ],
                "outbox": outbox,
                "router": router.state(accounts, sessions),
                "sessions": others,
                "setups": self._setups(accounts),
                "private": [name for name in accounts.accounts if accounts.private(name)],
                "trouble": trouble,
                "spaces": list(accounts.accounts),
                "version": __version__,
                "port": self.port,
            }

    def _named(self, parts: list[dict[str, Any]], accounts: config.Config) -> list[dict[str, Any]]:
        """A finished task is not in the state, so its title and its private account come with the proposal."""
        for way in (way for part in parts for way in part["ways"] if way["to"] == "task"):
            task = self.store.task(way["task"])
            way["title"] = task["title"]
            way["owner"] = task["space"] if accounts.private(task["space"]) else ""
        return parts

    def listed(self, text: str = "", task: str = "") -> list[dict[str, Any]]:
        """One task with all that was said, or a row for each task that the search finds."""
        with self.lock:
            if not task:
                return [
                    self._row(row, self.store.changes(row["id"])[-1]["at"]) for row in self.store.find(text)
                ]
            sessions, trouble = self._sessions()
            return [self._task(self.store.task(int(task)), sessions, config.load(), trouble, full=True)]

    def done(self, limit: str = "50", space: str = "", project: str = "", failed: str = "") -> dict[str, Any]:
        with self.lock:
            rows, days, projects = self.store.archive(int(limit), space, project, bool(failed))
        return {
            "tasks": [self._row(row, row["at"]) for row in rows],
            "total": sum(day["count"] for day in days),
            "days": [dict(day) for day in days],
            "projects": projects,
        }

    def similar(self, text: str = "", project: str = "") -> list[dict[str, Any]]:
        """Up to three tasks that look like the draft of a new one."""
        with self.lock:
            rows = self.store.similar(text, project)[:3]
            return [self._row(row, self.store.changes(row["id"])[-1]["at"]) for row in rows]

    @staticmethod
    def _row(row: sqlite3.Row, since: float) -> dict[str, Any]:
        keep = ("id", "title", "note", "state", "space", "kind", "account", "router", "found", "day")
        short = {key: row[key] for key in keep if key in row.keys()}  # noqa: SIM118
        return {**short, "needs": "", "repos": [Path(row["checkout"]).name], "since": since}

    def follow_pulls(self) -> None:
        """GitHub knows if a task is merged. Without gh, or for a repository that it cannot read, there is no hint."""
        while shutil.which("gh"):
            with self.lock:
                rows = [*self.store.tasks(time.time() - LATELY), *self.store.results()]
            for link in dict.fromkeys(link for row in rows for link in PULL.findall(row["refs"])):
                asked, state = self.pulls.get(link, (0, ""))
                if state != "MERGED" and time.time() - asked > PULL_AGE:
                    self.pulls[link] = (time.time(), pull_state(link))
            time.sleep(20)

    def follow_outbox(self) -> None:
        with closing(Store(self.store.path)) as own:
            while True:
                sent = False
                try:
                    sent = post_out(own, self.read_tree, self.acting)
                except Exception as error:  # noqa: BLE001 (config.json can have an error: the text waits)
                    log.failed("server.error", error, call="send")
                    time.sleep(10)
                if sent:
                    self.read_tree()
                    self.stale = True
                time.sleep(0.5)

    def _merged(self, row: sqlite3.Row) -> list[str]:
        """The pull requests of a task, if all of them are merged."""
        links = PULL.findall(row["refs"])
        return links if all(self.pulls.get(link, (0, ""))[1] == "MERGED" for link in links) else []

    def _finished(self, row: sqlite3.Row, needs: str, opened: bool) -> list[str]:
        """Why an open task looks finished. Only the agent or the user ends it: a wrong guess would hide work."""
        plan, merged = json.loads(row["plan"]), self._merged(row)
        planned = bool(plan) and row["step"] > len(plan)
        if (
            row["state"] in ENDED
            or needs not in ("", "closed", "silent", "fault")
            or (opened and row["busy"])
            or not ((merged and (planned or not plan)) or (planned and not opened))
            or self.store.still_open(row["id"])
        ):
            return []
        steps = [f"All {len(plan)} steps of the plan are done"] if len(plan) > 1 else []
        return [f"{link} is merged" for link in merged] + steps

    def follow_git(self) -> None:
        """Some git commands for each task are too slow for a request."""
        while True:
            for number, row in list(self.ending.items()):
                if time.time() - self.left.get(number, (0, []))[0] > LEFT_AGE:
                    with self.lock:
                        places = self.store.places(number)
                    facts = self._left(row, [tuple(place) for place in places])
                    if number in self.ending:
                        self.left[number] = (time.time(), facts)
            time.sleep(2)

    def _left(self, row: sqlite3.Row, places: list[tuple[str, str, str]]) -> list[tuple[str, bool]]:
        merged = bool(self._merged(row))
        facts = [
            fact
            for checkout, folder, branch in places or [(row["checkout"], row["project"], "")]
            for fact in config.left(checkout, folder, branch, merged)
        ]
        return list(dict.fromkeys(facts))

    def read_tree(self) -> None:
        with self.reading:
            try:
                self.tree = (time.time(), term.sessions(), "")
            except (term.TerminalError, ValueError, KeyError, TypeError) as error:
                self.tree = (time.time(), self.tree[1], f"agterm does not answer: {error}")
        self.stale = True

    def follow_events(self) -> None:
        """agterm reports a change at once. An agterm without events leaves only the timed reading."""
        pause = 1.0
        while True:
            started = time.time()
            try:
                with term.events() as self.events:
                    for line in self.events.stdout or ():
                        if json.loads(line).get("kind") not in QUIET:
                            self.moved.set()
            except (term.TerminalError, OSError, ValueError, AttributeError) as error:
                log.failed("agterm.error", error, call="events")
                print(f"agterm events: {type(error).__name__}", file=sys.stderr)
                self.stop()
            pause = 1.0 if time.time() - started > 60 else min(pause * 2, 60.0)
            time.sleep(pause)

    def follow_tree(self) -> None:
        while True:
            self.read_tree()
            # Events do not tell all: not which program runs, and not the folder of a session.
            streaming = self.events is not None and self.events.poll() is None
            self.moved.wait(EVENTS_AGE if streaming and not self.tree[2] else TREE_AGE)
            self.moved.clear()

    def watch(self) -> None:
        """Keeps the snapshot current, and does the work of autopilot while the page is closed."""
        steering = Store(self.store.path)
        due = 0.0
        while True:
            started = time.time()
            try:
                if started >= due:
                    due = started + TREE_AGE
                    for title, answer in steering.steer():
                        if OWN:
                            notify(title, f"Autopilot answered: {answer}")
                    # Without the tree of agterm, nobody knows which sessions are open.
                    for title in steering.wake(self.tree[1]) if self.tree[0] and not self.tree[2] else ():
                        if OWN:
                            notify(title, "The limit is over. The agent continues")
                    self.stale = True  # some things change with time only, and config.json can change
                self.current()
            except Exception as error:  # noqa: BLE001 (without this thread, the page gets no news)
                log.failed("server.error", error)
                print(f"{type(error).__name__}: {error}", file=sys.stderr)
            # A large state takes long to build: many writes must not keep the Mac busy with it.
            time.sleep(max(LOOK, 3 * (time.time() - started)))

    def follow_news(self) -> None:
        """Notifications and the mark on the hub's own session. agtermctl can be slow, thus apart."""
        tag = ""
        while True:
            tag = self.wait(tag, TREE_AGE)
            state = self.snapshot[2]
            if not OWN or not state:
                continue
            try:
                tasks = [task for task in state["now"] if task["needs"] and not task["pick"]]
                self.tell(tasks)
                # A closed session waits for no answer, thus it does not mark the hub.
                waits = [task for task in tasks if task["needs"] != "closed"] or [
                    other for other in state["sessions"] if other["needs"]
                ]
                mark = "blocked" if waits else "idle"
                if mark != self.marked:
                    term.ctl("session", "status", mark, "--target", OWN)
                    self.marked = mark
            except term.TerminalError as error:
                print(error, file=sys.stderr)

    def tell(self, tasks: list[dict[str, Any]]) -> None:
        """One notification when a task starts to wait for the user, but none for those that wait at the start."""
        waits = {(task["id"], task["needs"], (task["question"] or {}).get("id")): task for task in tasks}
        known, self.told = self.told, set(waits)
        for key in waits.keys() - known if known is not None else ():
            task = waits[key]
            if task["question"]:
                text = " / ".join(item["question"] for item in task["question"]["decisions"])
            elif task["needs"] == "result":
                text = f"{'Failed' if task['state'] == 'failed' else 'Finished'}: {task['note']}"
            elif task["needs"] == "fault":
                text = f"{FAULTS[task['fault']['why']]}: {task['fault']['text']}"
            else:
                text = WHY[task["needs"]]
            notify(task["title"], text)

    def _sessions(self) -> tuple[dict[str, dict[str, Any]], str]:
        at = self.tree[0]
        if not at or (self.pool is None and time.time() - at > TREE_AGE):
            self.read_tree()
        return self.tree[1], self.tree[2]

    def _task(
        self,
        row: sqlite3.Row,
        sessions: dict[str, dict[str, Any]],
        accounts: config.Config,
        trouble: str,
        full: bool = False,
    ) -> dict[str, Any]:
        """full: all that was said. The state has only the messages that the list shows."""
        node = sessions.get(row["session"], {})
        lives = self.store.agent_in(row["pane"])
        refs, ended = json.loads(row["refs"]), row["state"] in ENDED
        review = next((review["title"] for review in node.get("reviews", [])), "")
        needs = {"asking": "question", "quiet": "silent"}.get(row["state"], "")
        if ended:
            needs = "" if row["seen"] else "result"
        fault = None if ended else self.store.fault(row["id"])
        # After the user said "wait", the task needs nobody until that time.
        later = bool(fault and fault["again"] and node)
        if fault and needs == "silent":
            needs = "" if later else "fault"
        elif not ended and not needs and not later:
            # Nobody reports from a new session: it stands at a login or at "Trust this folder?".
            silent = not row["conversation"] and time.time() - row["updated"] > START
            # An agent that waits for someone else can also end its turn with a question for the user.
            asks = row["state"] == "working" and silent or node.get("status") == "blocked"
            needs = (
                "review" if review else "closed" if not node and not trouble else "terminal" if asks else ""
            )
        finished = self._finished(row, needs, bool(node))
        if finished or needs in ("result", "closed", "silent", "fault"):
            self.ending[row["id"]] = row
        else:
            self.ending.pop(row["id"], None)
            self.left.pop(row["id"], None)  # the next result can leave something different
        opened = open_tasks(self.store) if needs == "result" and node else {}
        stopped = node and needs == "terminal"
        text, dialog = self._shown(node) if stopped else ("", "")
        if stopped and not row["conversation"] and (why := self.store.refused(row["id"])):
            text, dialog = why, ""
        said = self.store.messages(row["id"]) if full else self.store.highlights(row["id"])
        messages = [dict(message) for message in said]
        question = dict(self.store.message(row["question"])) if row["question"] else None
        if question:
            question = {**question, "decisions": json.loads(question["decisions"])}
        repositories = [
            Path(row["checkout"]).name,
            *(found[1] for ref in refs if (found := REPOSITORY.search(ref))),
        ]
        changes = self.store.changes(row["id"])
        return {
            **dict(row),
            "refs": refs,
            "plan": json.loads(row["plan"]),
            "messages": messages,
            "question": question,
            "needs": needs,
            "review": review,
            "text": dialog or text,
            "dialog": bool(dialog),
            "repos": list(dict.fromkeys(repositories)),
            "effort": node.get("workspace")
            or next(
                (
                    other["workspace"]
                    for other in sessions.values()
                    if other["workspace_id"] == row["workspace"]
                ),
                "",
            ),
            "since": changes[-1]["at"] if changes else row["updated"],
            "changes": [dict(change) for change in changes],
            "awaits": self.store.awaits(row["id"]),
            "letters": [dict(letter) for letter in self.store.letters(row["id"])] if full else [],
            "helpers": sum(other.get("parent") == row["session"] for other in sessions.values()),
            "pick": self.store.pick(row),
            "finished": finished,
            # Why "Move to Done" must leave the sessions of a result open.
            "stays": held(sessions, row["session"], opened)
            if needs == "result" and node and row["session"] not in opened
            else "",
            "left": self.left.get(row["id"], (0, None))[1],  # None: not known yet
            "open": bool(node),
            # Without the hooks, or after /clear, nothing in that pane can take a message.
            "reachable": bool(node and lives and lives.conversation == row["conversation"]),
            "launch": None if trouble else accounts.launcher(row["kind"], row["account"], row["router"]),
            "setup": accounts.key(row["kind"], row["account"], row["router"]),
            "fault": {**dict(fault), "reset": usage.reset(fault["text"], fault["said"])} if fault else None,
            "quiet": self._quiet(row) if node and not needs else 0,
            "spent": dict(zip(("output", "cost"), self.store.spent(row["id"]))),
            "stops": [
                dict(stop)
                for stop in self.store.db.execute(
                    "select at, ended, why from fault where task=? order by id", (row["id"],)
                )
            ],
        }

    def _quiet(self, row: sqlite3.Row) -> float:
        """Since when a working agent writes nothing, if that is long. 0: it writes, or nobody knows."""
        if row["state"] != "working" or not row["busy"] or not row["conversation"]:
            return 0
        files = self.store.transcripts(row["conversation"])
        sign = max(usage.last_sign(files), row["updated"]) if files else 0
        return sign if sign and time.time() - sign >= SILENCE else 0

    def _setups(self, accounts: config.Config) -> list[dict[str, Any]]:
        """The agents that can continue a task, and how each of them did lately."""
        found: dict[str, dict[str, Any]] = {}
        since = time.time() - LATELY

        def one(kind: str, account: str, router: str) -> dict[str, Any]:
            key = accounts.key(kind, account, router)
            line = accounts.launcher(kind, account, router)
            other = accounts.launch.get(f"{kind} {account} *", "")  # the line for a model of any name
            empty = {"launch": key, "command": line, "any": other, "worked": 0, "fault": None, "models": []}
            return found.setdefault(key, empty)

        for key in accounts.launch:
            kind, account, router = [*key.split(" ", 2), "", ""][:3]
            if router != "*":
                one(kind, account, router)
        for turn in self.store.turns(since):
            if accounts.launcher(turn["agent"], turn["account"], turn["router"]):
                setup = one(turn["agent"], turn["account"], turn["router"])
                setup["worked"] = max(setup["worked"], turn["at"])
                if turn["model"] not in setup["models"]:
                    setup["models"].append(turn["model"])
        for stop in self.store.faults(since):
            if accounts.launcher(stop["agent"], stop["account"], stop["router"]):
                setup = one(stop["agent"], stop["account"], stop["router"])
                setup["fault"] = {
                    "at": stop["said"],
                    "why": stop["why"],
                    "reset": usage.reset(stop["text"], stop["said"]),
                }
        return list(found.values())

    def numbers(self, space: str = "") -> dict[str, Any]:
        with self.lock, self.store.read_at_once():
            accounts = config.load()
            return usage.numbers(
                self.store,
                lambda row: accounts.key(row["kind"], row["account"], row["router"]),
                lambda link: self.pulls.get(link, (0, ""))[1] == "MERGED",
                space,
            )

    def _other(self, node: dict[str, Any], accounts: config.Config) -> dict[str, Any]:
        folder, reviews = node.get("cwd") or "", [review["title"] for review in node.get("reviews", [])]
        home = self._keep("checkout", folder, config.checkout, "") if folder else ""
        busy = node.get("status") == "active"
        text, dialog = ("", "") if reviews or busy else self._shown(node)
        # A menu that the user opened also covers the input. Only a blocked agent needs the user.
        text = dialog if dialog and node.get("status") == "blocked" else text
        return {
            "session": node["id"],
            "agent": term.agent(node),
            "busy": busy,
            "title": node["name"],
            "effort": node["workspace"],
            "open": True,
            "repos": [Path(home).name] if home else [],
            "review": reviews[0] if reviews else "",
            "space": self._keep("owner", folder, lambda path: accounts.owner(path, []), "") if folder else "",
            "needs": "review" if reviews else "terminal" if text or node.get("status") == "blocked" else "",
            "since": node.get("statusSince") or 0,
            "text": text,
            "dialog": bool(dialog),
        }

    @staticmethod
    def _screen(session: str) -> tuple[str, str]:
        """The question that the agent left on its screen, and the dialog that covers its input."""
        try:
            text = term.screen(session)
        except term.TerminalError:
            return "", ""
        return term.question_on(text) or "", term.dialog(text)

    def _shown(self, node: dict[str, Any]) -> tuple[str, str]:
        # A screen that was read before the last change of status says nothing about this turn.
        stamp = (node.get("status"), node.get("statusSince"))
        return self._keep("screen", node["id"], self._screen, ("", ""), stamp)

    def _keep(
        self, kind: str, key: str, make: Callable[[str], Any], default: Any, stamp: Hashable = None
    ) -> Any:
        """Git and screens are too slow for every build. After start(), they are read in the background."""
        at, was, value = self.cached.get((kind, key), (0, stamp, default))
        if at and was == stamp and time.time() - at <= SCREEN_AGE:
            return value
        if self.pool is None:
            value = make(key)
            self.cached[kind, key] = (time.time(), stamp, value)
            return value
        if (kind, key) not in self.fetching:
            self.fetching.add((kind, key))
            self.pool.submit(self._fetch, kind, key, make, stamp)
        return value if was == stamp else default

    def _fetch(self, kind: str, key: str, make: Callable[[str], Any], stamp: Hashable) -> None:
        try:
            value = make(key)
            with self.lock:
                self.cached[kind, key] = (time.time(), stamp, value)
                self.stale = True
        finally:
            self.fetching.discard((kind, key))


def encode(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode(errors="replace")


def etag(body: bytes) -> str:
    return f'"{hashlib.sha1(body).hexdigest()}"'


def pull_state(link: str) -> str:
    try:
        asked = subprocess.run(
            ["gh", "pr", "view", link, "--json", "state", "--jq", ".state"],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return asked.stdout.strip()


def session_name(text: str, repository: str) -> str:
    """A name until the agent gives a better one. Never agent-hub alone: agent-hub open finds the hub by it."""
    words = [word.strip(string.punctuation) for word in text.split()]
    words = [word for word in words if WORD.fullmatch(word) and not COMMON.fullmatch(word)][:3]
    if len(words) < 2:
        words = [*(words or [Path(repository).name[:27]]), "task"]
    return textwrap.shorten(" ".join(words), 32, placeholder="", break_on_hyphens=False)


def workspaces() -> tuple[dict[str, str], list[str]]:
    """The workspace of each repository that has a session, and the names of all workspaces with sessions."""
    nodes = [node for node in term.sessions().values() if node["workspace"]]
    used: dict[str, str] = {}
    for folder, name in dict.fromkeys((node.get("cwd") or "", node["workspace"]) for node in nodes):
        if folder:
            used.setdefault(config.checkout(folder), name)
    return used, list(dict.fromkeys(node["workspace"] for node in nodes))


def where(accounts: config.Config) -> dict[str, Any]:
    """The choices for a new task."""
    projects: dict[str, dict[str, str]] = {}
    try:
        used, names = workspaces()
    except term.TerminalError:
        used, names = {}, []
    names_of = accounts.names()
    with ThreadPoolExecutor() as pool:  # git says the owner of each repository
        owners = list(pool.map(lambda path: accounts.owner(str(path), []), names_of.values()))
    for (name, path), owner in zip(names_of.items(), owners):
        projects[name] = {
            "path": str(path),
            "name": name,
            "space": owner,
            "workspace": used.get(str(path), path.name),
        }
    return {
        "projects": list(projects.values()),
        "workspaces": names,
        "launch": [key for key in accounts.launch if "*" not in key],
        "private": [name for name in accounts.accounts if accounts.private(name)],
    }


# What an action calls after it changed agterm and before it writes, so that no build shows a task whose new
# session is not in the tree yet, or a closed session as one without a task.
Reread = Callable[[], None]


def launch_command(accounts: config.Config, agent: str, owners: dict[str, str]) -> str:
    """The command of an agent that the user selected. owners has the account of each repository."""
    command = accounts.launch.get(agent)
    if not command or "*" in command:
        raise HubError(f"config.json has no launch command '{agent}'")
    for path, owner in owners.items():
        if accounts.private(owner) and agent.split(" ")[1:2] != [owner]:
            raise HubError(f"{Path(path).name} is {owner}: start an agent of that account")
    return command


@contextmanager
def closes_on_fault(session: str) -> Iterator[None]:
    """A session that gets no task after a fault must not stay open: its agent knows nothing."""
    try:
        yield
    except Exception:
        with suppress(term.TerminalError):
            term.ctl("session", "close", "--undoable", "--target", session)
        raise


def ordered(
    store: Store, body: dict[str, Any]
) -> tuple[config.Config, list[str], dict[str, str], str, set[str]]:
    """A new task that can start: its folders, their owners, the command of its agent, whose work the text is."""
    accounts, text, folder = config.load(), str(body["text"]).strip(), str(body["project"])
    if not text:
        raise HubError("say what to do")
    folders = list(dict.fromkeys([folder, *map(str, body.get("also", []))]))
    known = accounts.folders_with_code()
    for path in folders:
        if Path(path) not in known:
            raise HubError(f"{path} is not in the project folders of config.json")
    owners = {path: accounts.owner(path, []) for path in folders}
    command = launch_command(accounts, body["launch"], owners)
    account = body["launch"].split(" ", 2)[1]
    theirs = reserved(store, accounts, body)
    helpers = str(body.get("workers") or "").split(" ")[1:2] if body.get("team") else []
    if any(theirs - {name} for name in (account, *helpers)):
        raise HubError(f"this text is {min(theirs)}: start only agents of that account")
    return accounts, folders, owners, command, theirs


def begin(store: Store, body: dict[str, Any], reread: Reread) -> int:
    """A new task: its text waits in the hub for the agent that starts in the new session."""
    accounts, folders, owners, command, theirs = ordered(store, body)
    text, folder = str(body["text"]).strip(), folders[0]
    kind, account, *router = body["launch"].split(" ", 2)
    told = files.told(body.get("files") or [])  # before a session opens: a file can be gone
    team = TEAM if body.get("team") else ""
    if team and (workers := body.get("workers")):
        team += WORKERS.format(agent=workers, command=launch_command(accounts, workers, owners))
    elif team and theirs:
        team += LIMIT.format(account=account)
    name = str(body.get("workspace") or "").strip()[:60] or workspaces()[0].get(folder, Path(folder).name)
    session = term.open_session(command, session_name(text, folder), folder, "", name)
    agent = Agent(kind, session, "", "", account, "".join(router))
    more = [f"Repositories of this task: {', '.join(folders)}"] if len(folders) > 1 else []
    more += [told] if told else []
    more += [team] if team else []
    # One private repository, or a private agent that wrote the draft, makes the task private.
    space = min(theirs, default=owners[folder]) or account
    goal = str(body.get("goal") or "")
    with closes_on_fault(session):
        reread()
        task = store.begin(agent, text, folder, space, bool(body.get("autopilot")), "\n\n".join(more), goal)
    for path in reversed(folders):  # the agent starts in the first
        store.works_in(task, config.checkout(path), path, "")
    store.recall(task, lambda row: accounts.recalls(row, agent, space))
    return task


def reserved(store: Store, accounts: config.Config, body: dict[str, Any]) -> set[str]:
    """The private accounts whose work is in a text: by its repositories, and by the agent that wrote the draft.

    named has the repositories that the words name, also if the text goes to a task that exists.
    """
    paths = [body.get("project"), *(body.get("also") or []), *(body.get("named") or [])]
    paths = [str(path) for path in paths if path]
    spaces = {accounts.owner(path, []) for path in paths}
    if body.get("draft"):
        spaces.add(store.draft(int(body["draft"]))["space"])
    if body.get("space"):
        spaces.add(str(body["space"]))
    return set(filter(accounts.private, spaces))


def mine(task: sqlite3.Row, theirs: set[str]) -> None:
    """A private text goes only to a task of its account. The space says who can read the task."""
    if theirs - {task["account"]} or theirs - {task["space"]}:
        raise HubError(
            f"this text is {min(theirs)}, and the task is not: agents of other accounts can read it"
        )


def addressed(store: Store, body: dict[str, Any]) -> sqlite3.Row:
    """A task that can get the text."""
    task = store.task(int(body["task"]))
    if not str(body["text"]).strip():
        raise HubError("say what to do")
    mine(task, reserved(store, config.load(), body))
    if task["question"]:
        raise HubError("this task asks you something: open it and answer first")
    reachable(store, task)
    return task


def reachable(store: Store, task: sqlite3.Row) -> None:
    """An open session can have a different agent or conversation now, for example after /clear."""
    if node := term.sessions().get(task["session"]):
        now = store.current(task["conversation"]) if task["conversation"] else None
        if now and now["id"] != task["id"]:
            raise HubError(f"the agent of this task works on task {now['id']} now: add the text there")
        lives = store.agent_in(task["pane"])
        known = lives and lives.conversation == task["conversation"] and term.agent(node) == task["kind"]
        if task["conversation"] and not known:
            raise HubError("the agent of this task cannot take messages: look at its terminal")


def add(store: Store, body: dict[str, Any], reread: Reread) -> int:
    """The text goes to a task that exists. A closed session starts again, and its agent then reads the text there."""
    task = addressed(store, body)
    text = "\n\n".join(filter(None, [str(body["text"]).strip(), files.told(body.get("files") or [])]))
    if task["session"] not in term.sessions():
        proceed(store, task, reread)
    store.answer(task["id"], None, text)
    return task["id"]


def used(store: Store, body: dict[str, Any]) -> None:
    """An agent has the text and the files now. What the user removed from the draft goes."""
    names, seen = body.get("files") or [], body.get("seen") or []
    if body.get("draft"):
        files.drop(store.use_draft(int(body["draft"]), names, seen))


def confirm(store: Store, body: dict[str, Any]) -> sqlite3.Row:
    """The task that asks. What cannot be undone needs a look at its question, not one button for some texts."""
    task = store.task(int(body["task"]))
    if not str(body["text"]).strip():
        raise HubError("the answer is empty")
    if not task["question"] or task["question"] != body.get("question"):
        raise HubError("the question changed, read the new one first")
    asked = store.message(task["question"])
    if len(json.loads(asked["decisions"])) > 1:
        raise HubError(f"“{task['title']}” asks more than one question: open it and answer each")
    if asked["guarded"]:
        raise HubError(
            f"“{task['title']}” asks for something that cannot be undone: open it and answer there"
        )
    mine(task, reserved(store, config.load(), body))
    reachable(store, task)
    return task


def settle(store: Store, body: dict[str, Any], reread: Reread) -> int:
    """The answer to a question. A closed session starts again, and its agent then reads the answer there."""
    task = confirm(store, body)
    text = "\n\n".join(filter(None, [str(body["text"]).strip(), files.told(body.get("files") or [])]))

    def answer() -> None:
        store.answer(task["id"], task["question"], text)

    if task["session"] in term.sessions():
        answer()
    else:
        proceed(store, task, reread, answer)
    return task["id"]


SENDS: dict[str, tuple[Callable[..., Any], Callable[[Store, dict[str, Any], Reread], int]]] = {
    "begin": (ordered, begin),
    "add": (addressed, add),
    "answer": (confirm, settle),
}


def place(store: Store, accounts: config.Config, body: dict[str, Any]) -> str:
    """The private account that has the work of a text, by the place to which it goes, or empty."""
    task = store.task(int(body["task"])) if body.get("task") else None
    # An agent of a private account can also have other work, so its account counts only if nobody owns the folder.
    agent = str(body.get("launch") or " ").split(" ")[1]
    owner = task["space"] if task else accounts.owner(str(body.get("project") or ""), []) or agent
    return min({*reserved(store, accounts, body), *filter(accounts.private, [owner])}, default="")


def order_of(part: dict[str, Any], shared: dict[str, Any]) -> dict[str, Any]:
    """A part can be private work also if the draft is not."""
    return {**part, **shared, "space": shared["space"] or part.get("space") or ""}


def send(store: Store, body: dict[str, Any]) -> int:
    """Texts for some places. They go out in some seconds, so that the user can take them back."""
    text, ticket = str(body.get("text") or ""), str(body.get("ticket") or "")
    if known := store.queued(ticket, text):
        return known
    accounts = config.load()
    shared = {"draft": body.get("draft"), "files": body.get("files") or [], "seen": body.get("seen") or []}
    shared["base"] = body.get("base")
    # The draft can go before the texts do, and they stay as private as it was.
    shared["space"] = min(reserved(store, accounts, {"draft": shared["draft"]}), default="")
    parts = [{**part, "state": "", "fault": ""} for part in body["parts"]]
    if not parts:
        raise HubError("there is nothing to send")
    for part in parts:
        SENDS[part["do"]][0](store, order_of(part, shared))
    owners = {place(store, accounts, order_of(part, shared)) for part in parts}
    if shared["files"] and len(owners) > 1:
        raise HubError("the files would go to different accounts: send the texts one by one")
    order = {
        **shared,
        "input": body.get("input"),
        "ticket": ticket,
        # Undo makes a draft of the full text, as private as the places of its parts.
        "text": text or "\n\n".join(str(part["text"]) for part in parts),
        "whose": max(owners),
        "parts": parts,
    }
    return store.queue(order, TAKE_BACK)


def post_out(store: Store, reread: Reread, acting: AbstractContextManager[Any] | None = None) -> bool:
    """Send what is due. A text that cannot go to its place becomes a draft: nothing is lost, and nothing goes twice."""
    if not (row := store.due()):
        return False
    accounts, body = config.load(), json.loads(row["body"])
    shared = {"space": body["space"], "files": body["files"]}
    for number, part in enumerate(body["parts"]):
        if part["state"] in ("done", "failed"):
            continue
        order, fault, sent = order_of(part, shared), "", 0
        if part["state"]:
            fault = "the hub stopped while it sent this: look if the agent has it"
        else:
            part["state"] = "going"
            store.posted(row["id"], body)
            try:
                with acting or nullcontext():  # an update of the hub waits for the end of this
                    sent = SENDS[part["do"]][1](store, order, reread)
            except (HubError, term.TerminalError) as error:
                fault = str(error)
            except Exception as error:  # noqa: BLE001 (the other texts must still go out)
                log.failed("server.error", error, call="send")
                fault = "the hub had an error"
        if fault:
            if part["do"] == "answer" and store.task(part["task"])["question"] == part["question"]:
                store.autopilot(part["task"], False)  # the user decided: autopilot must not say the opposite
            kept = files.copies(body["files"])
            store.add_draft(
                part["text"], str(part.get("project") or ""), place(store, accounts, order), files=kept
            )
        part.update(state="failed" if fault else "done", fault=fault, task=sent or part.get("task"))
        store.posted(row["id"], body)
        if sent:
            judge(store, accounts, body["input"], body["parts"][number])
    used(store, body)
    store.posted(row["id"], body, ended=True)
    return True


def judge(store: Store, accounts: config.Config, number: int | None, part: dict[str, Any]) -> None:
    """The router learns where its text went, but not the name of a private repository of another account."""
    asked = store.db.execute("select * from input where id=?", (number,)).fetchone() if number else None
    if not asked:
        return
    parts = json.loads(asked["parts"])
    mine = [n for n in part.get("part") or [] if isinstance(n, int) and 0 <= n < len(parts)]
    chosen = f"task {part['task']}"
    if part["do"] == "begin":
        names = {str(path): name for name, path in accounts.names().items()}
        owner = accounts.owner(part["project"], [])
        secret = accounts.private(owner) and owner != asked["account"]
        chosen = "new" if secret else f"new {names.get(part['project'], '')}"
    for nth in mine:  # two phrases for one task go out as one
        ways = [
            f"task {way['task']}" if way["to"] == "task" else f"{way['to']} {way.get('name', '')}"
            for way in parts[nth]["ways"]
        ]
        store.judge(asked["account"], parts[nth]["text"], " or ".join(map(str.strip, ways)), chosen.strip())


def type_in(store: Store, session: str, text: str, new: bool = False) -> None:
    """Type the user's words in a session without a task. new asks the agent to open one."""
    node = term.sessions().get(session, {})
    pane = next((surface["paneID"] for surface in node.get("surfaces", []) if surface["kind"] == "left"), "")
    kind = term.agent(node)
    if not kind or not pane:
        raise HubError("no Claude Code or Pi in this session")
    if any(task["session"] == session for task in store.tasks(time.time())):
        raise HubError("this session already has a task")
    if node.get("status") == "active":
        raise HubError("the agent works now, try again when its turn ends")
    if new and kind == "pi" and not store.agent_in(pane):
        raise HubError("this Pi does not know the hub yet: type /reload in its terminal")
    if why := term.enter(session, pane, text, tries=5):
        accounts, known = config.load(), store.agent_in(pane)
        owner = accounts.owner(node["cwd"], []) if node.get("cwd") else ""
        secret = accounts.secret(owner, known.account if known else "")
        screen = "" if secret else term.keep(session, pane, 0)
        log.write("track.refused" if new else "say.refused", why, session=session, screen=screen)
        raise HubError("the terminal has a draft or a dialog: finish it there, then try again")


def proceed(
    store: Store,
    task: sqlite3.Row,
    reread: Reread,
    answer: Callable[[], None] = lambda: None,
    swapped: tuple[tuple[str, str, str], str, str] | None = None,
) -> None:
    """Continue a task whose session is closed, on the same agent, account and router profile.

    answer runs when the session is open: if none opens, the question stays.
    swapped: the agent that replaces it, its command, and more words for its first message.
    """
    sessions = term.sessions()
    if task["session"] in sessions:
        raise HubError("the session of this task is still open")
    agent, command, more = swapped or (
        None,
        config.load().launcher(task["kind"], task["account"], task["router"]),
        "",
    )
    if not command:
        raise HubError(f"config.json has no launch command for '{task['kind']} {task['account']}'")
    # A new agent does not know the worktree, and the work that is not committed is there.
    worked = [place["folder"] for place in reversed(store.places(task["id"]))] if swapped else []
    folder = next(
        (path for path in (*worked, task["project"], task["checkout"]) if Path(path).is_dir()), None
    )
    if not folder:
        raise HubError(f"{task['checkout']} is gone")
    known = any(node["workspace_id"] == task["workspace"] for node in sessions.values())
    name = session_name(task["title"], task["checkout"])
    session = term.open_session(command, name, folder, task["workspace"] if known else "")
    with closes_on_fault(session):
        reread()
        answer()
        store.continued(task["id"], session, command, agent, more)


def swap(store: Store, task: sqlite3.Row, body: dict[str, Any], reread: Reread) -> None:
    """A different agent continues the task. The old session closes first: two agents never write in one folder."""
    accounts = config.load()
    agent, command = accounts.setup(str(body["launch"]), str(body.get("model") or "").strip())
    if task["state"] in ENDED:
        raise HubError("this task has ended already")
    for name in (task["space"], task["account"]):
        if accounts.private(name) and agent[1] != name:
            raise HubError(f"this task is {name}: only an agent of that account can continue it")
    if not any(Path(path).is_dir() for path in (task["project"], task["checkout"])):
        raise HubError(f"{task['checkout']} is gone")
    sessions, session = term.sessions(), task["session"]
    if session in sessions:
        opened = open_tasks(store)
        if opened.get(session) != task["id"]:
            raise HubError("the session of this task has a different task now")
        if why := held(sessions, session, opened, its_own=False):
            raise HubError(why)
        # An undoable close keeps the shell for some time, and an agent that works would go on there.
        undoable = [] if sessions[session].get("status") == "active" else ["--undoable"]
        term.ctl("session", "close", *undoable, "--target", session)
        reread()
    fault, words = store.fault(task["id"]), str(body.get("text") or "").strip()
    more = " You replace the agent that worked on it. Its work can be in the folder and not committed: look at git"
    more += " status before you change a file."
    more += f" It stopped with this error: {fault['text'][:300]}" if fault else ""
    more += f"\n\n{words}" if words else ""
    proceed(store, task, reread, swapped=(agent, command, more))


def open_tasks(store: Store) -> dict[str, int]:
    """The task that is open in each session."""
    return {task["session"]: task["id"] for task in store.tasks(time.time())}


def held(
    sessions: dict[str, dict[str, Any]], session: str, opened: dict[str, int], its_own: bool = True
) -> str:
    """Why the hub must not close this session. agterm closes its companions with it.

    its_own: the agent of the session itself can also be a reason.
    """
    team = [
        *([sessions[session]] if its_own else []),
        *(other for other in sessions.values() if other.get("parent") == session),
    ]
    if any(member.get("status") in ("active", "blocked") or member.get("reviews") for member in team):
        return "an agent of this session still works or asks something, look at its terminal first"
    if number := next((opened[member["id"]] for member in team if member["id"] in opened), 0):
        return f"a companion of this session has its own open task {number}"
    return ""


def shut(store: Store, session: str, reread: Reread) -> None:
    """The user closes a session that has no task."""
    sessions = term.sessions()
    node = sessions.get(session)
    if not node or session == OWN or node.get("parent") or not term.agent(node):
        raise HubError("no Claude Code or Pi in this session")
    opened = open_tasks(store)
    if session in opened or any(task["session"] == session for task in store.results()):
        raise HubError("this session has a task")
    if why := held(sessions, session, opened):
        raise HubError(why)
    if term.question_on(term.screen(session)):  # agterm does not mark each question as blocked
        raise HubError("the agent in this session asks something, look at its terminal first")
    term.ctl("session", "close", "--undoable", "--target", session)
    reread()


def close(store: Store, task: sqlite3.Row, reread: Reread, keep: bool = False) -> None:
    """The user read the result: the task stays in Done. The session goes, unless the user keeps it."""
    if task["state"] not in ENDED:
        raise HubError("this task has no result yet")
    sessions = term.sessions()
    if task["session"] in sessions and not keep:
        opened = open_tasks(store)
        if task["session"] in opened:
            return store.read(task["id"])  # the agent has a new task in this session
        if why := held(sessions, task["session"], opened):
            raise HubError(why)
        term.ctl("session", "close", "--undoable", "--target", task["session"])
        reread()
    store.read(task["id"])


def still_asks(session: str, seen: str | None) -> None:
    """seen is the question on the screen that the user answers. A newer one must not get this answer."""
    if seen and term.question_on(term.screen(session)) != seen:
        raise HubError("the question changed, read the new one first")


def act(store: Store, name: str, body: dict[str, Any], reread: Reread, port: int = PORT) -> dict[str, Any]:
    if name == "report":
        return doctor.ask_for_fix(int(body["task"]), str(body["expected"]), port)
    if name == "select":
        session = str(body["session"])
        term.ctl("session", "select", "--target", session)
        return {"name": term.sessions().get(session, {}).get("name", "")}
    elif name == "draft":
        if body.get("delete"):
            seen = (str(body["base"]), body["files"]) if "base" in body else None
            names = store.drop_draft(int(body["draft"]), seen)
            if not body.get("keep"):  # the text on the page has them now
                files.drop(names)
        else:
            names, seen = body.get("files") or [], body.get("seen") or []
            number, text = int(body["draft"]), str(body["text"])
            words = {name: body.get(name) for name in ("project", "space")}
            space = min(reserved(store, config.load(), words), default="") if any(words.values()) else ""
            if "base" in body and not store.has_draft(number):  # a different page sent or deleted it
                project = str(body.get("project") or "")
                names = files.copies(names)
                moved = store.add_draft(text, project, space, files=names)
                return {"moved": moved, "files": names}
            files.drop(store.edit_draft(number, text, names, seen, body.get("base"), space))
    elif name == "listen":
        voice.ready()  # not after the user spoke

        def left(name: str, where: tuple[str, str]) -> None:
            with closing(Store(store.path)) as own:
                recorded(own, name, where)

        return {"file": microphone.start(draft_place(store, config.load(), body), left)}
    elif name == "heard":
        return heard(store, str(body["file"]), bool(body.get("cancel")))
    elif name == "later":
        # The user writes the next text already.
        project, space = draft_place(store, config.load(), body)
        store.add_draft(str(body.get("text") or ""), project, space, files=list(map(str, body["files"])))
    elif name == "correct":
        return corrected(store, body)
    elif name == "forget":
        files.drop([str(body["file"])])
    elif name == "paste":
        return {"file": files.paste()}
    elif name == "route":
        accounts, account = config.load(), str(body["account"])
        if other := reserved(store, accounts, body) - {account}:
            raise HubError(f"the router of {account} must not read the work of {min(other)}")
        images = sum(not files.sound(file) for file in body.get("files") or [])
        text, selected = str(body["text"]).strip(), str(body.get("selected") or "")
        return {"input": router.ask(store, accounts, account, text, selected, images)}
    elif name == "router":
        return {"session": router.start(config.load(), str(body["account"]))}
    elif name == "track":
        type_in(store, str(body["session"]), TRACK, new=True)
    elif name == "say":
        session, text = str(body["session"]), str(body["text"]).strip()
        if not text:
            raise HubError("the answer is empty")
        still_asks(session, body.get("seen"))
        type_in(store, session, text)
    elif name == "answer":
        # A button is one key press away, so its answer can still be undone.
        task, text = store.task(int(body["task"])), body.get("text")
        if body.get("answers") and task["question"]:
            decisions = json.loads(store.message(task["question"])["decisions"])
            if len(body["answers"]) != len(decisions):
                raise HubError("the question changed, read the new one first")
            text = brief.compose(decisions, [str(answer) for answer in body["answers"]])
            text += f"\n\n{more}" if (more := str(body.get("more") or "").strip()) else ""
        still_asks(task["session"], body.get("seen"))
        store.answer(task["id"], body.get("question"), str(text), hold=HOLD if body.get("undo") else 0)
    elif name == "send":
        return {"id": send(store, body)}
    elif name == "unsend":
        back = store.unqueue(int(body["id"]))
        files.drop(back.get("gone", []))
        return back
    elif name == "hurry":
        store.hurry(int(body["id"]))
    elif name == "undo":
        store.undo(int(body["task"]))
    elif name == "autopilot":
        store.autopilot(int(body["task"]), bool(body["on"]))
    elif name == "dismiss":
        store.dismiss(int(body["task"]), bool(body.get("done")))
    elif name == "restore":
        store.restore(int(body["task"]))
    elif name == "unfinished":
        store.unfinished(int(body["task"]))
    elif name == "continue":
        proceed(store, store.task(int(body["task"])), reread)
    elif name == "await":
        store.later(int(body["task"]), float(body["at"]))
    elif name == "replace":
        swap(store, store.task(int(body["task"])), body, reread)
    elif name == "close":
        close(store, store.task(int(body["task"])), reread, bool(body.get("keep")))
    elif name == "shut":
        shut(store, str(body["session"]), reread)
    else:
        raise HubError(f"no action {name}")
    return {}


def number(asked: Any) -> int:
    """The task that a request is about, for the log. The request can be anything."""
    task = asked.get("task") if isinstance(asked, dict) else 0
    return task if isinstance(task, int) else 0


def answered(store: Store, body: dict[str, Any]) -> tuple[str, str]:
    """The account that gets this answer, and the folder of its session."""
    if body.get("task"):
        return store.task(int(body["task"]))["account"] or "", ""
    node = term.sessions().get(str(body["session"]), {})
    pane = next((one["paneID"] for one in node.get("surfaces", []) if one["kind"] == "left"), "")
    agent = store.agent_in(pane)
    return agent.account if agent else "", node.get("cwd") or ""


def draft_place(store: Store, accounts: config.Config, body: dict[str, Any]) -> tuple[str, str]:
    """The project and the account of a draft, so that private work stays private there."""
    if body.get("task") or body.get("session"):
        account, folder = answered(store, body)
        space = (
            store.task(int(body["task"]))["space"]
            if body.get("task")
            else folder and accounts.owner(folder, [])
        )
        return "", next((one for one in (space, account) if one and accounts.private(one)), account)
    project = store.draft(int(body["draft"]))["project"] if body.get("draft") else ""
    return project, min(reserved(store, accounts, body), default="")


def heard(store: Store, name: str, cancel: bool = False) -> dict[str, Any]:
    where = microphone.stop(name)
    try:
        if cancel:
            files.drop([name])
            return {}
        return recorded(store, name, where)
    finally:
        microphone.unsaved.discard(name)


def recorded(store: Store, name: str, where: tuple[str, str]) -> dict[str, Any]:
    """The recording is a draft first, and the page takes it from there: the page can be gone at any time."""
    draft = store.add_draft("", *where, files=[name])
    got = receive(name)
    if got.get("text"):
        store.hear_draft(draft, got["text"])
    return {**got, "draft": draft}


def corrected(store: Store, body: dict[str, Any]) -> dict[str, Any]:
    """The words of the user go to Claude on the account that also gets the text itself, and to no other one."""
    accounts, text = config.load(), str(body["text"])
    if body.get("task") or body.get("session"):
        account = answered(store, body)[0]
    else:
        account = str(body["account"])
        if reserved(store, accounts, body) - {account}:
            return {"text": ""}
    launcher = accounts.launcher("claude", account, "") if accounts.voice.get("correct", True) else None
    if not launcher:
        return {"text": ""}
    known = accounts.names()
    with ThreadPoolExecutor() as pool:  # git says the owner of each repository
        owners = pool.map(lambda path: accounts.owner(str(path), []), known.values())
        names = [
            name for name, owner in zip(known, owners) if owner == account or not accounts.private(owner)
        ]
    try:
        return {"text": voice.correct(text, launcher, names)}
    except HubError as error:
        return {"text": "", "fault": str(error)}


def receive(name: str) -> dict[str, Any]:
    """A file that the user put on the page. A sound becomes text, and stays if that fails."""
    if not files.sound(name):
        return {"file": name}
    try:
        return {"file": name, "text": voice.text(files.find(name))}
    except HubError as error:
        return {"file": name, "fault": str(error)}


def page_said(body: dict[str, Any]) -> None:
    """What only the page knows: that it showed a question, and its own errors."""
    if body["what"] == "question.shown":
        log.write("question.shown", task=int(body["task"]), q=int(body["q"]), by="page")
    elif body["what"] == "page.error":
        name, where = str(body.get("name")), str(body.get("where"))
        log.write(
            "page.error",
            name if re.fullmatch(r"[A-Za-z]*Error", name) else "Error",
            where=where if re.fullmatch(r"page\.js:\d+:\d+", where) else "",
            by="page",
            every=60,
        )


class Hub(ThreadingHTTPServer):
    view: View

    def handle_error(self, request: Any, client_address: Any) -> None:
        error = sys.exc_info()[1]
        if error and not isinstance(error, ConnectionError):  # a page that goes away is no error
            log.failed("server.error", error)
            super().handle_error(request, client_address)


def server(store: Store, port: int = PORT) -> Hub:
    view, version = View(store), __version__
    lists: dict[str, Callable[..., Any]] = {
        "/api/tasks": view.listed,
        "/api/done": view.done,
        "/api/similar": view.similar,
        "/api/numbers": view.numbers,
    }

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True  # headers and body are two writes

        def _reply(self, status: int, body: bytes, kind: str, **headers: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for key, value in headers.items():
                self.send_header(key.replace("_", "-"), value)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, value: Any) -> None:
            self._reply(status, encode(value), "application/json")

        def _local(self) -> bool:
            """A web page elsewhere can point a name at 127.0.0.1; its Host and Origin give it away.

            The port can be any: agterm shows this page on an iPhone or a second Mac through a free port there.
            """
            host = self.headers.get("Host", "")
            origin = self.headers.get("Origin")
            return bool(LOOPBACK.fullmatch(host)) and origin in (None, f"http://{host}")

        def _stream(self) -> None:
            """Says at once that the state changed. A ping tells the page that the server still works."""
            # An image or a script of another site sends no Origin, but it cannot ask for a stream.
            wanted = "text/event-stream" in self.headers.get("Accept", "")
            if not wanted or self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                return self._json(403, {"error": "not from the hub page"})
            if not view.streams.acquire(blocking=False):
                return self._json(503, {"error": "too many open pages"})
            try:
                self.connection.settimeout(10)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                sent, tag, pinged = "", view.current()[0], time.time()
                # The browser sends nothing more: something to read means that it closed the connection.
                while not select.select([self.connection], [], [], 0)[0]:
                    if tag != sent:
                        self.wfile.write(f"retry: 1000\ndata: {tag}\n\n".encode())
                        sent = tag
                    elif time.time() - pinged >= PING:
                        self.wfile.write(b"event: ping\ndata: -\n\n")
                        pinged = time.time()
                    tag = view.wait(sent, 1)
            except OSError:
                pass  # the page is gone
            finally:
                view.streams.release()

        def _file(self, name: str) -> None:
            # An image of another site sends no Origin.
            if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                return self._json(403, {"error": "not from the hub page"})
            try:
                data = files.find(name).read_bytes()
            except (HubError, OSError):
                return self._json(404, {"error": "this file is gone"})
            kind = {**files.IMAGES, **files.SOUNDS}[name.rpartition(".")[2]]
            self._reply(200, data, kind, Cross_Origin_Resource_Policy="same-origin")

        def _receive(self, size: int) -> None:
            # A form on another site cannot send this content type without asking first.
            if not self._local() or self.headers.get("Content-Type") != "application/octet-stream":
                self.close_connection = True
                return self._json(403, {"error": "not from the hub page"})
            if size > files.MOST:
                self.close_connection = True  # the rest of the file is not read
                return self._json(413, {"error": f"the file is larger than {files.MOST >> 20} MB"})
            try:
                return self._json(200, receive(files.keep(self.rfile.read(size))))
            except (HubError, OSError) as error:
                log.failed("action.refused", error, call="file")
                self._json(409, {"error": str(error)})

        def do_GET(self) -> None:
            if not self._local():
                return self._json(403, {"error": "not from this Mac"})
            if self.path in FILES:
                name, kind = FILES[self.path]
                # agterm adds its theme colors as an inline style.
                return self._reply(
                    200,
                    (PAGE / name).read_bytes(),
                    f"{kind}; charset=utf-8",
                    Content_Security_Policy="default-src 'none'; style-src 'self' 'unsafe-inline'; "
                    "script-src 'self'; connect-src 'self'; img-src 'self'; media-src blob:; frame-ancestors 'none'",
                )
            if self.path == "/api/events":
                return self._stream()
            address = urlsplit(self.path)
            if address.path == "/api/file":
                return self._file(parse_qs(address.query).get("name", [""])[0])
            try:
                if address.path == "/api/version":  # also when an update deleted the files of the page
                    value: Any = {"agent-hub": version}
                elif address.path == "/api/state":
                    return self._tagged(*view.current()[:2])
                elif address.path in lists:
                    query = {key: values[0] for key, values in parse_qs(address.query).items()}
                    value = lists[address.path](**query)
                elif address.path == "/api/level":
                    return self._json(200, microphone.listen(parse_qs(address.query).get("file", [""])[0]))
                elif address.path == "/api/start":
                    value = where(config.load())
                else:
                    return self._json(404, {"error": "no such page"})
            except HubError as error:
                return self._json(409, {"error": str(error)})
            except (TypeError, ValueError) as error:
                log.failed("server.error", error)
                return self._json(400, {"error": f"bad request: {error}"})
            body = encode(value)
            self._tagged(etag(body), body)

        def _tagged(self, tag: str, body: bytes) -> None:
            if self.headers.get("If-None-Match") == tag:
                return self._reply(304, b"", "application/json", ETag=tag)
            self._reply(200, body, "application/json", ETag=tag)

        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            if self.path == "/api/file":
                return self._receive(size)
            # A form on another site cannot send this content type without asking first.
            if not self._local() or self.headers.get("Content-Type") != "application/json":
                self.close_connection = True  # what is not read here would count as the next request
                return self._json(403, {"error": "not from the hub page"})
            if size > 1 << 20:
                self.close_connection = True
                return self._json(413, {"error": "the text is longer than 1 MB"})
            body = self.rfile.read(size)
            name = self.path.removeprefix("/api/")
            started, asked = time.time(), {}
            try:
                asked = json.loads(body)
                # On an iPhone, the page has a different port, and the user does not sit at this microphone.
                if name == "listen" and not self.headers["Host"].endswith(f":{hub.server_port}"):
                    raise HubError("the microphone is on the Mac of the hub: open the page there")
                if name == "log":
                    page_said(asked)
                    return self._json(200, {})
                # A connection for each request: a slow agterm must not hold the connection of the snapshot.
                with view.acting if name in TERMINAL else nullcontext(), closing(Store(store.path)) as own:
                    done = act(own, name, asked, view.read_tree, hub.server_port)
                if name in TERMINAL:
                    view.read_tree()
                    session = str(asked.get("session") or "")
                    log.write("action.done", name, session=session, ms=int((time.time() - started) * 1000))
                view.stale = True
                view.current()  # the page asks next, and it must see what this action did
            except (HubError, term.TerminalError) as error:
                what = "action.refused" if isinstance(error, HubError) else "action.failed"
                log.failed(what, error, task=number(asked), call=name)
                return self._json(409, {"error": str(error)})
            except (KeyError, TypeError, ValueError) as error:
                log.failed("server.error", error, task=number(asked), call=name)
                return self._json(400, {"error": f"bad request: {error}"})
            self._json(200, done)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    hub = Hub(("127.0.0.1", port), Handler)
    hub.view, view.port = view, hub.server_port
    return hub
