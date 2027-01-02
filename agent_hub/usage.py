"""What the agents use and where the time goes: tokens, errors of the providers, and the numbers of a week."""

from __future__ import annotations

import json
import re
import statistics
import time
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from agent_hub.store import Store

DAYS = 7
# What a provider says when the money or the allowance is used up. Claude Code gives many of these the error "unknown".
LIMIT = re.compile(
    r"\b(402|429)\b|quota|billing|credit balance|insufficient (credit|fund|balance)|too many requests|"
    r"(usage|spend(ing)?|rate|session|weekly|monthly|daily|hour|your|mo) limit",
    re.IGNORECASE,
)
SIGN_IN = re.compile(
    r"\b(401|403)\b|api key|log ?in\b|sign ?in\b|unauthori[sz]ed|token (has )?expired", re.IGNORECASE
)
# An error of these kinds is not about the allowance, whatever its text says.
NO_LIMIT = ("invalid_request", "max_output_tokens", "model_not_found")
PULL = re.compile(r"https://github\.com/[^/\s]+/[^/\s]+/pull/\d+")


def fault(text: str, error: str = "") -> str:
    """Why a provider refused: limit, signin or provider."""
    if error in ("rate_limit", "billing_error"):
        return "limit"
    if error in ("authentication_failed", "oauth_org_not_allowed"):
        return "signin"
    if error not in NO_LIMIT:
        if LIMIT.search(text):
            return "limit"
        if SIGN_IN.search(text):
            return "signin"
    return "provider"


def plain(text: str) -> str:
    """The sentence in an error that a provider sent as JSON: '401 {"error": {"message": "invalid key"}}'."""
    found = re.search(r'^([^{]*)\{.*?"message"\s*:\s*("(?:[^"\\]|\\.)*")', text, re.DOTALL)
    try:
        return f"{found[1]}{json.loads(found[2])}" if found else text
    except ValueError:
        return text


# "resets 4:40pm (Europe/Berlin)", "resets Jan 4 at 9am", "resets 16:40", "try again in 2 hours".
RESET = re.compile(
    r"resets?(?: at| on)? (?:(?P<month>[A-Z][a-z]{2})[a-z]* (?P<day>\d{1,2})(?:,| at)* )?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d\d))? ?(?P<half>[ap]m)?\b(?: \((?P<zone>[\w/+-]+)\))?",
    re.IGNORECASE,
)
IN = re.compile(r"\bin (?:about |~)?(\d+) ?(m|h|d)(?:in(?:ute)?s?|(?:ou)?rs?|ays?)?\b", re.IGNORECASE)
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def reset(text: str, at: float) -> float:
    """When the limit ends, as the error of this time says. 0: it does not say, or nobody can read it."""
    if found := IN.search(text):
        return at + int(found[1]) * {"m": 60, "h": 3600, "d": 86400}[found[2].lower()]
    if not (found := RESET.search(text)) or not (found["minute"] or found["half"]):
        return 0
    try:
        zone = ZoneInfo(found["zone"]) if found["zone"] else None
        then = datetime.fromtimestamp(at, zone)
        hour = int(found["hour"])
        if found["half"]:
            hour = hour % 12 + (12 if found["half"].lower() == "pm" else 0)
        over = then.replace(hour=hour, minute=int(found["minute"] or 0), second=0, microsecond=0)
        if found["month"]:
            over = over.replace(month=MONTHS.index(found["month"].lower()) + 1, day=int(found["day"]))
            if over < then - timedelta(days=1):
                over = over.replace(year=over.year + 1)
        elif over <= then:
            over += timedelta(days=1)
        return over.timestamp()
    except (ValueError, OSError, ZoneInfoNotFoundError):
        return 0


def transcripts(path: str) -> list[Path]:
    """The transcript of a conversation of Claude Code, and those of its subagents."""
    main = Path(path)
    return [main, *main.with_suffix("").rglob("*.jsonl")]


def read(store: Store, conversation: str, path: str) -> None:
    """Counts what Claude Code wrote since the last time. Only the new part of each file is read."""
    for file in transcripts(path):
        was = store.reading(str(file), conversation)
        try:
            with file.open("rb") as lines:
                lines.seek(was["place"])
                new = lines.read()
        except OSError:
            continue
        new = new[: new.rfind(b"\n") + 1]  # the last line can be half written
        if not new:
            continue
        last, turns = was["last"], []
        for line in new.splitlines():
            if b'"usage"' not in line:
                continue
            try:
                entry = json.loads(line)
                said = entry["message"]
                # Each block of a message is a line, and each has the usage of the whole message.
                if entry["type"] != "assistant" or said["model"] == "<synthetic>" or said["id"] == last:
                    continue
                at = datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()
                turns.append((at, said["model"], int(said["usage"]["output_tokens"]), 0.0))
                last = said["id"]
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        store.count(was, was["place"] + len(new), last, turns)


def told(store: Store, conversation: str, turns: Any) -> None:
    """Counts what Pi reports: all its messages, each with its time in milliseconds."""
    was = store.reading(f"pi:{conversation}", conversation)
    try:
        new = [
            (one["at"] / 1000, str(one["model"]), int(one["output"]), float(one["cost"]))
            for one in turns
            if one["at"] > was["place"]
        ]
    except (TypeError, KeyError, ValueError):
        return
    if new:
        store.count(was, max(round(at * 1000) for at, *_ in new), "", new)


def last_sign(files: Iterable[str]) -> float:
    """When the agent last wrote something, also a subagent of it."""
    times = [0.0]
    for file in files:
        for path in transcripts(file):
            try:
                times.append(path.stat().st_mtime)
            except OSError:
                continue
    return max(times)


def spans(store: Store, task: int, now: float) -> list[tuple[float, float, str]]:
    """What a task did from when to when. A fault is a part of the time in which the task was quiet."""
    changes = store.changes(task)
    stops = store.db.execute("select at, ended from fault where task=? order by at", (task,)).fetchall()
    found = []
    for change, following in zip(changes, [*changes[1:], None]):
        start, end, state = change["at"], following["at"] if following else now, change["state"]
        if state in ("done", "failed"):
            continue
        for stop in stops if state == "quiet" else ():
            first, last = max(start, stop["at"]), min(end, stop["ended"] or now)
            if first < last:
                found += [(start, first, state), (first, last, "fault")]
                start = last
        found.append((start, end, state))
    return [span for span in found if span[0] < span[1]]


def numbers(
    store: Store, key: Callable[[Any], str], merged: Callable[[str], bool], space: str = ""
) -> dict[str, Any]:
    """The last seven days. key names the setup of an agent as config.json does."""
    now, today = time.time(), date.today()
    days = [(today - timedelta(days=back)).isoformat() for back in reversed(range(DAYS))]
    since = datetime.combine(today - timedelta(days=DAYS - 1), datetime.min.time()).timestamp()
    rows = store.db.execute(
        "select * from task where (updated>=?1 or state not in ('done','failed')) and (?2='' or space in (?2,''))",
        (since, space),
    ).fetchall()
    finished = {day: {"day": day, "done": 0, "failed": 0, "merged": 0} for day in days}
    times: dict[str, float] = {"working": 0, "user": 0, "waiting": 0, "fault": 0}
    setups: dict[str, dict[str, Any]] = {}
    pulls: set[str] = set()

    def setup(row: Any) -> dict[str, Any]:
        empty = {"launch": key(row), "tasks": set(), "failed": 0, "output": 0, "cost": 0.0, "limits": 0}
        return setups.setdefault(empty["launch"], empty)

    for row in rows:
        last = store.changes(row["id"])[-1:]
        if row["state"] in ("done", "failed") and last and last[0]["at"] >= since:
            day = finished[date.fromtimestamp(last[0]["at"]).isoformat()]
            day[row["state"]] += 1
            new = {link for link in PULL.findall(row["refs"]) if merged(link)} - pulls
            day["merged"] += len(new)
            pulls |= new
        for start, end, state in spans(store, row["id"], now):
            name = {"asking": "user", "quiet": "user"}.get(state, state)
            times[name] += max(0.0, end - max(start, since))
    for turn in store.turns(since, space):
        one = setup({"kind": turn["agent"], "account": turn["account"], "router": turn["router"]})
        one["tasks"].add(turn["task"])
        one["output"] += turn["output"]
        one["cost"] += turn["cost"]
    stops = store.faults(since, space)
    for stop in stops:
        one = setup({"kind": stop["agent"], "account": stop["account"], "router": stop["router"]})
        one["tasks"].add(stop["task"])
        one["limits" if stop["why"] == "limit" else "failed"] += 1
    answers = store.db.execute(
        "select answer.at - question.at from message answer join message question on question.id=answer.question"
        " join task on task.id=answer.task where answer.kind='answer' and answer.author='user' and answer.at>=?1"
        " and (?2='' or task.space in (?2,''))",
        (since, space),
    ).fetchall()
    lost = sum(
        min(stop["ended"] or now, now) - max(stop["at"], since) for stop in stops if stop["why"] == "limit"
    )
    table = [{**one, "tasks": len(one["tasks"])} for one in setups.values()]
    return {
        "days": list(finished.values()),
        "done": sum(day["done"] for day in finished.values()),
        "failed": sum(day["failed"] for day in finished.values()),
        "merged": len(pulls),
        "answer": statistics.median(row[0] for row in answers) if answers else None,
        "lost": lost,
        "limits": sum(stop["why"] == "limit" for stop in stops),
        "times": times,
        "output": sum(one["output"] for one in table),
        "cost": sum(one["cost"] for one in table),
        "setups": sorted(table, key=lambda one: -one["output"]),
    }
