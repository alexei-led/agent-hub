"""The way of each message of the user to the agent, and the step where it ends. It only reads.

A report has only numbers, codes and times: no text of a task and no name of a project. It can go to another agent.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from agent_hub import brief, log
from agent_hub.store import ENDED, HubError, Store, database

Line = dict[str, Any]
WAYS = 10  # a long task has many: the newest tell what happens now
LATE = 30  # seconds after which a missing step is a fault, not a step that is not done yet
TURN = 90
# Why the hub could not type, see term.enter().
NOT_TYPED = {
    "draft": "the input of the terminal had a draft",
    "dialog": "a dialog covered the input of the terminal",
    "no_echo": "the input did not show the typed character",
    "agterm": "agterm did not take the text",
}
SENDER = {
    "answer": "by you on the page",
    "autopilot": "by autopilot",
    "text": "you wrote on the page",
    "task": "you started the task on the page",
    "resumed": "you asked to continue",
}
# Lines of the log that mean that something did not work.
FAULTS = ("server.error", "command.error", "command.refused", "action.failed", "action.refused", "hub.failed")


def open_store() -> Store:
    path = database()
    if not path.exists():
        raise HubError(f"there is no database yet at {short(path)}")
    return Store(path, read_only=True)


def short(path: Path) -> str:
    """Without the name of the user."""
    home, text = str(Path.home()), str(path)
    return "~" + text[len(home) :] if text.startswith(home + os.sep) else text


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # it runs, but we may not signal it
    return True


def clock(at: float) -> str:
    return time.strftime("%m-%d %H:%M:%S", time.localtime(at))


def span(seconds: float) -> str:
    seconds = max(seconds, 0)
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, rest = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min {rest} s"


MARKS = {"ok": "✓", "wait": "…", "bad": "✗", "none": "–"}


class Way:
    """Steps with a mark each: ok, wait (not yet), bad (it stopped here) or none (does not apply)."""

    def __init__(self, title: str, start: float):
        self.lines, self.last, self.end = [title], start, ""

    def step(self, mark: str, name: str, at: float = 0, note: str = "") -> None:
        when = f"{clock(at)}  +{span(at - self.last):<11}" if at else " " * 29
        self.lines.append(f"  {MARKS[mark]} {name:<10}{when}{note}".rstrip())
        self.last = at or self.last

    def done(self, end: str) -> str:
        return "\n".join([*self.lines, f"  → {end}"])


class Trace:
    def __init__(self, store: Store, task_id: int, lines: list[Line], now: float):
        self.store, self.now = store, now
        self.task: sqlite3.Row = store.task(task_id)
        self.messages = store.messages(task_id)
        self.since = lines[0]["at"] if lines else None  # the log starts here
        self.lines = [line for line in lines if line.get("task") == task_id]

    def find(self, *what: str, **fields: Any) -> Line | None:
        return next(
            (
                line
                for line in self.lines
                if line["what"] in what and all(line.get(k) == v for k, v in fields.items())
            ),
            None,
        )

    def covers(self, at: float) -> bool:
        return self.since is not None and at >= self.since

    def ways(self) -> list[str]:
        found = []
        for message in self.messages:
            if message["kind"] == "question":
                found.append(self.question(message))
            elif message["author"] == "user" and not message["question"] and message["kind"] in SENDER:
                way = Way(f"message {message['id']} · {clock(message['at'])}", message["at"])
                found.append(self.delivery(way, message))
        return found

    def question(self, asked: sqlite3.Row) -> str:
        decisions = json.loads(asked["decisions"])
        why = asked["guarded"]
        kind = (
            f"for you only: {why}"
            if isinstance(why, str) and not why.isdigit()
            else "for you only, without a reason"
            if why
            else "with a recommendation"
            if brief.recommended(decisions)
            else "without a recommendation"
        )
        count = f"{len(decisions)} decision{'s' if len(decisions) > 1 else ''}"
        way = Way(f"question {asked['id']} · {clock(asked['at'])} · {count}, {kind}", asked["at"])
        way.step("ok", "asked", asked["at"])
        if shown := self.find("question.shown", q=asked["id"]):
            way.step("ok", "shown", shown["at"], "on the page")
        if undone := self.find("answer.undone", q=asked["id"]):
            way.step("none", "undone", undone["at"], "you took an answer back")

        answer = next(
            (m for m in self.messages if m["question"] == asked["id"] and m["author"] == "user"), None
        )
        if answer:
            return self.delivery(way, answer)
        later = [m for m in self.messages if m["id"] > asked["id"]]
        following = next((m["id"] for m in later if m["kind"] == "question"), float("inf"))
        typed = next((m for m in later if m["kind"] == "note" and m["id"] < following), None)
        if typed:
            way.step("ok", "answered", typed["at"], "you typed in the terminal")
            return way.done("complete")
        if self.task["question"] == asked["id"] and self.task["state"] not in ENDED:
            way.step("wait", "answered", note="it waits for you")
            unseen = not shown and self.covers(asked["at"]) and self.now - asked["at"] > LATE
            return way.done(
                "ends at asked: no page showed it" if unseen else "ends at answered: it waits for you"
            )
        closed = self.find("question.closed", q=asked["id"])
        reason = f"the agent or you went on ({closed['why']})" if closed else "no answer is recorded"
        way.step("none", "answered", closed["at"] if closed else 0, reason)
        return way.done("closed without an answer")

    def delivery(self, way: Way, message: sqlite3.Row) -> str:
        held = max(message["at"] - self.now, 0)
        way.step("ok", "answered", min(message["at"], self.now), SENDER[message["kind"]])
        claim = self.find("answer.claimed", msg=message["id"])
        if not claim and (read := self.find("answer.read", msg=message["id"])):
            way.step("ok", "read", read["at"], "with the whole task, by agent-hub resume or a new session")
            return way.done("complete")
        if not claim and not message["delivered"]:
            return self.not_claimed(way, held)
        at = claim["at"] if claim else message["delivered"]
        by = f"by process {claim['pid']}" if claim else "from the database"
        way.step("ok", "claimed", at, by)

        kind = self.task["kind"]
        outcome = self.find("answer.typed", "answer.notice", "answer.sent", msg=message["id"])
        notice = bool(outcome and outcome["what"] == "answer.notice")
        if notice and outcome:
            why = NOT_TYPED.get(outcome.get("why", ""), "unknown reason")
            screen = (
                f". Screen: {short(log.home() / 'screens' / outcome['screen'])}"
                if outcome.get("screen")
                else ""
            )
            note = f"not typed: {why}. Sent as a notice, which does not count as your input{screen}"
            way.step("bad", "typed", outcome["at"], note)
        elif outcome:
            sent = outcome["what"] == "answer.sent"
            way.step(
                "ok", "sent" if sent else "typed", outcome["at"], "to Pi" if sent else "into the terminal"
            )
        elif not self.covers(at):
            way.step("none", "typed", note="the log does not go back to this time")
        elif self.now - at < LATE or (claim and not self.turn(at) and alive(claim["pid"])):
            way.step("wait", "typed", note="now")
            return way.done("ends at claimed: it types now")
        elif self.turn(at) and not self.user_typed(at):
            # A hook or a Pi from before the update delivers, but writes no line.
            way.step("none", "sent" if kind == "pi" else "typed", note="not recorded, but a turn followed")
        elif kind == "pi":
            way.step(
                "bad", "sent", note="the Pi extension did not record it. After an update, type /reload in Pi"
            )
            return way.done("ends at claimed: not sent to Pi")
        else:
            way.step("bad", "typed", note="the hook ended before it typed or sent the text")
            return way.done("ends at claimed: not typed")

        turn = self.turn(at)
        if turn:
            way.step("ok", "turn", turn, "the agent worked")
            return way.done("complete, but by a notice, not as your input" if notice else "complete")
        if not self.covers(at):
            return way.done("ends at claimed: the log does not tell more")
        if self.now - at < TURN:
            way.step("wait", "turn", note="not yet")
            return way.done("ends at typed: the turn can still start")
        way.step("bad", "turn", note="the agent reported no turn after this")
        return way.done("ends at typed: no turn followed")

    def user_typed(self, after: float) -> bool:
        """The next turn came from the user in the terminal, so it does not show that the message arrived."""
        started = next(
            (line for line in self.lines if line["at"] >= after and line["what"] == "turn.started"), None
        )
        return bool(started and started.get("why") == "user" and started["at"] <= self.turn(after))

    def nobody(self) -> str:
        """Why no agent takes messages for this task, whatever its marks say."""
        if not self.task["conversation"]:
            if self.store.refused(self.task["id"]):
                return "the agent in the new session has a different account or kind: examine accounts and launch"
            return "no agent has started in the new session"
        current = self.store.current(self.task["conversation"])
        if current and current["id"] != self.task["id"]:
            return f"its conversation went on with task {current['id']}"
        return ""

    def not_claimed(self, way: Way, held: float) -> str:
        if held:
            way.step("wait", "claimed", note=f"held {span(held)} so that you can undo")
            return way.done("ends at answered: held for undo")
        if why := self.nobody():
            way.step("bad", "claimed", note=why)
            return way.done(f"ends at answered: {why}")
        if self.task["busy"]:
            way.step("wait", "claimed", note="the agent works; it takes this when its turn ends")
            return way.done("ends at answered: the agent works")
        waiter = self.task["waiter"]
        if waiter and alive(waiter):
            way.step("wait", "claimed", note=f"process {waiter} waits and did not take it")
        else:
            way.step("bad", "claimed", note="no process of the agent waits for your messages")
        return way.done("ends at answered: not taken")

    def turn(self, after: float) -> float:
        """When the agent did something after this time."""
        line = next(
            (
                line
                for line in self.lines
                if line["at"] >= after
                and line["what"]
                in ("turn.started", "turn.ended", "turn.broke", "turn.nudged", "question.asked", "task.waits")
            ),
            None,
        )
        if line:
            return float(line["at"])
        return next((m["at"] for m in self.messages if m["author"] == "agent" and m["at"] > after), 0)

    def header(self) -> str:
        task, waiter = self.task, self.task["waiter"]
        agent = self.nobody() or ("works" if task["busy"] else "idle")
        process = (
            ""
            if not waiter or task["busy"]
            else f", process {waiter} {'waits' if alive(waiter) else 'is gone'}"
        )
        pilot = "on" if task["autopilot"] else "off"
        return f"task {task['id']} · state {task['state']} · {task['kind']} · agent {agent}{process} · autopilot {pilot}"

    def report(self, most: int = WAYS) -> str:
        ways = self.ways()
        parts = [self.header()]
        if len(ways) > most:
            parts.append(f"({len(ways) - most} older are not shown)")
        parts += ways[-most:] or ["no question and no message of yours yet"]
        faults = [line for line in self.lines if line["what"] in FAULTS][-WAYS:]
        if faults:
            parts.append("\n".join(["did not work, from the log:", *(f"  {fault(line)}" for line in faults)]))
        parts.append(f"log: {short(log.home() / 'log')}" + ("" if self.since else " (empty)"))
        return "\n\n".join(parts)


def fault(line: Line) -> str:
    details = " ".join(f"{name}={line[name]}" for name in ("why", "call", "where", "code") if name in line)
    return f"{clock(line['at'])} {line['what']} {details}"


def report(task_id: int, ways: int = WAYS) -> str:
    store = open_store()
    try:
        with store.read_at_once():
            return Trace(store, task_id, log.read(), time.time()).report(ways)
    finally:
        store.close()
