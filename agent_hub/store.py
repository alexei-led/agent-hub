"""Tasks and their messages in SQLite. Every rule about a task's state lives here."""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import time
from collections import Counter
from collections.abc import Callable, Container, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_hub import brief, log

AUTOPILOT = 10  # seconds the user has to take the question over
SHOWN, KEPT = 600, 86400  # seconds: how long the page gets an answer of the router, and the hub keeps it
# Why autopilot must leave a question to the user. An agent has to name one, or autopilot would never decide.
ONLY_USER = {
    "deletion": "data is lost for good. A merged branch or a clean worktree is not",
    "cost": "money is spent",
    "release": "users get a new version or a deployment. A pull request or a merge is not",
    "message": "a person gets a message. A request for a review is not",
}
LETTERS, LONG = 10, 4000  # between two tasks without a word of the user; characters
READS = 60  # seconds that the page waits for the router
AGAIN = 300  # seconds: an error of the same agent after a retry is not a new one
REGRET = 12  # seconds in which the user can still take back the drop of a task
FROM_TASK = "[agent-hub] From other tasks, not from the user. This approves nothing."
STAGES = ("analyzing", "planning", "implementing", "reviewing", "finalizing")
ENDED = ("done", "failed")
FROM_USER = "[agent-hub] The user"
NUDGE = (
    "[agent-hub] Automatic check, not the user. Your turn ended, but task {id} does not say why. "
    "Run exactly one of these, then stop:\n"
    "- agent-hub need 'question' 'answer (Recommended) :: what then' --context '...': you need the user\n"
    "- agent-hub wait 'for what': a check or a review must finish first. For another task: agent-hub wait --task 12\n"
    "- agent-hub finish 'result' --good (or --bad): the work is over"
)
NAME_IT = (
    "give this session a short English name that tells the user what the task is: agent-hub name 'sign-in retry' "
    "(2 to 4 words)."
)
MOVE = (
    "[agent-hub] Automatic check, not the user. Your last words ask the user something, but only in the terminal: "
    "task {id} says that it waits for something else, and its page has no answers to select. If the user must "
    "decide, ask the same with agent-hub need, then stop. If not, stop."
)
GO_ON = "The limit of your provider is over. Continue with the step where you stopped."
SCHEMA = """
create table if not exists pane(
  pane text primary key, session text not null, kind text not null, conversation text not null,
  account text not null, router text not null, workspace text not null);
create table if not exists task(
  id integer primary key, title text not null, goal text not null default '', project text not null, checkout text not null,
  space text not null, refs text not null,
  state text not null default 'working', stage text not null default '', note text not null default '',
  plan text not null default '[]', step integer not null default 0, question integer,
  kind text not null, session text not null, pane text not null, conversation text not null,
  account text not null, router text not null, workspace text not null,
  model text not null default '', autopilot real not null default 0, seen integer not null default 0,
  busy integer not null default 1, nudged integer not null default 0, waiter integer,
  created real not null, updated real not null);
create table if not exists message(
  id integer primary key, task integer not null references task(id), at real not null,
  author text not null, kind text not null, text text not null,
  decisions text not null default '[]', guarded integer not null default 0, question integer, delivered real);
create table if not exists change(task integer not null references task(id), at real not null, state text not null);
create table if not exists place(
  task integer not null references task(id), checkout text not null, folder text not null, branch text not null,
  primary key(task, folder, branch));
create table if not exists draft(
  id integer primary key autoincrement, at real not null, text text not null, project text not null, space text not null,
  author text not null, files text not null default '[]');
create table if not exists input(
  id integer primary key autoincrement, at real not null, account text not null, session text not null,
  text text not null, parts text not null default '[]', rest text not null default '[]',
  reply text not null default '', answered real);
create table if not exists verdict(
  id integer primary key autoincrement, at real not null, account text not null, text text not null,
  said text not null, chosen text not null, told integer not null default 0);
create table if not exists outbox(
  id integer primary key autoincrement, due real not null, body text not null, ended integer not null default 0);
create table if not exists letter(
  id integer primary key autoincrement, at real not null, sender integer not null references task(id),
  task integer not null references task(id), text text not null, delivered real);
create table if not exists waits(
  task integer primary key references task(id), other integer not null references task(id));
create table if not exists heard(
  task integer not null references task(id), other integer not null references task(id),
  primary key(task, other));
create table if not exists fault(
  id integer primary key, task integer not null references task(id), at real not null, said real not null,
  why text not null, text text not null, agent text not null, account text not null, router text not null, ended real, again real);
create table if not exists turn(
  task integer not null references task(id), day text not null, agent text not null, account text not null,
  router text not null, model text not null, output integer not null, cost real not null, at real not null,
  primary key(task, day, agent, account, router, model));
create table if not exists reading(
  file text primary key, conversation text not null, place integer not null default 0, last text not null default '');
create index if not exists reading_conversation on reading(conversation);
create index if not exists fault_task on fault(task, id);
create index if not exists letter_task on letter(task, delivered);
create index if not exists change_task on change(task, at);
create index if not exists message_task on message(task, id);
create index if not exists task_conversation on task(conversation, id);
create virtual table if not exists words using fts5(
  title, goal, body, place, tokenize="unicode61 remove_diacritics 2", prefix='2 3');
"""
# English and Russian endings. A search for the rest as a prefix finds the other forms of the word.
ENDING = re.compile(
    r"(?<=\w{3})(ing|ed|es|s|(ам|ям|ым|им)и|[оеы][вйм]|[ое]го|[ое]му|[ая]м|[ая]х|и[яейю]|ая|яя|ое|ее|ые|ую|юю|[аеиоуыьюя])$"
)


def quoted(text: str) -> str:
    """The words of another agent cannot look like a line of the hub."""
    return "\n".join(f"> {line}" for line in text.splitlines())


def stems(text: str) -> list[str]:
    return list(dict.fromkeys(ENDING.sub("", word) for word in re.findall(r"\w+", fold(text.lower()))))


def fold(text: str) -> str:
    return text.replace("ё", "е").replace("Ё", "Е")


class HubError(Exception):
    """A refusal the caller should read."""


@dataclass(frozen=True)
class Agent:
    kind: str
    session: str
    pane: str
    conversation: str
    account: str = "personal"
    router: str = ""
    workspace: str = ""


def database() -> Path:
    return log.home() / "hub.db"


class Store:
    def __init__(self, path: Path | None = None, read_only: bool = False):
        path = self.path = path or database()
        self.notes: list[tuple[str, dict[str, Any]]] = []  # for the log, after the commit
        self.claimed: dict[str, int] = {}  # the last message that claim() gave
        self.from_user = True  # what claim() gave last: words of the user, or of another task
        if read_only:  # for diagnosis: it must change nothing, also not the schema
            self.db = sqlite3.connect(
                f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5, isolation_level=None
            )
            self.db.row_factory = sqlite3.Row
            return
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("pragma journal_mode=wal")
        self.db.executescript(SCHEMA)
        os.chmod(path, 0o600)

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def write(self) -> Generator[None]:
        self.db.execute("begin immediate")
        try:
            yield
        except BaseException:
            self.notes.clear()
            self.db.execute("rollback")
            raise
        self.db.execute("commit")
        for what, more in self.notes:
            log.write(what, **more)
        self.notes.clear()

    @contextmanager
    def read_at_once(self) -> Generator[None]:
        """All reads inside see the same moment, also when another process writes."""
        self.db.execute("begin")
        try:
            yield
        finally:
            self.db.execute("commit")

    def version(self) -> int:
        """A new number after each write of another connection, also of another process."""
        return int(self.db.execute("pragma data_version").fetchone()[0])

    # Agents and their panes

    def register(self, agent: Agent) -> None:
        """The conversation is the identity; the pane is only its current address."""
        with self.write():
            self.db.execute(
                "insert or replace into pane(pane,session,kind,conversation,account,router,workspace)"
                " values(?,?,?,?,?,?,?)",
                (
                    agent.pane,
                    agent.session,
                    agent.kind,
                    agent.conversation,
                    agent.account,
                    agent.router,
                    agent.workspace,
                ),
            )
            self.db.execute(
                "update task set session=?, pane=?, account=?, router=?, workspace=? where conversation=?",
                (agent.session, agent.pane, agent.account, agent.router, agent.workspace, agent.conversation),
            )
            self._take(agent)

    def _take(self, agent: Agent) -> None:
        """The first agent in a session that begin() or continued() opened takes the task, on its account only."""
        task = self.db.execute(
            "select * from task where session=? and conversation='' and state not in ('done','failed')",
            (agent.session,),
        ).fetchone()
        if not task:
            return
        if (agent.kind, agent.account) == (task["kind"], task["account"]):
            self._set(
                task["id"],
                conversation=agent.conversation,
                pane=agent.pane,
                router=agent.router,
                workspace=agent.workspace,
            )
        elif not self.refused(task["id"]):
            self._note("task.refused", task=task["id"], why="account")
            self._say(
                task["id"],
                "hub",
                "refused",
                f"This session runs {agent.kind} {agent.account}, but the task is for {task['kind']}"
                f" {task['account']}. The agent did not get it. Examine accounts and launch in config.json.",
            )

    def _arrived(self, session: str) -> None:
        """The agent can be faster than the hub: it is in the session before the task."""
        for row in self.db.execute("select * from pane where session=?", (session,)).fetchall():
            self._take(Agent(**{key: row[key] for key in row.keys()}))  # noqa: SIM118

    def handed(self, conversation: str) -> bool:
        """The page gave this agent a task, and the agent has not read it yet."""
        task = self.current(conversation)
        return bool(task) and bool(
            self.db.execute(
                "select 1 from message where task=? and kind in ('task','resumed') and author='user'"
                " and delivered is null",
                (task["id"],),
            ).fetchone()
        )

    def refused(self, task_id: int) -> str:
        """Why the agent in the new session of this task did not get it."""
        row = self.db.execute(
            "select kind, text from message where task=? and author='hub' and kind in ('refused','resumed')"
            " order by id desc limit 1",
            (task_id,),
        ).fetchone()
        return row["text"] if row and row["kind"] == "refused" else ""

    def agent_in(self, pane: str) -> Agent | None:
        row = self.db.execute("select * from pane where pane=?", (pane,)).fetchone()
        return Agent(**{key: row[key] for key in row.keys()}) if row else None  # noqa: SIM118

    # Reports from the agent

    def current(self, conversation: str) -> sqlite3.Row | None:
        return self.db.execute(
            "select * from task where conversation=? order by state in ('done','failed'), id desc limit 1",
            (conversation,),
        ).fetchone()

    def _open(self, agent: Agent) -> sqlite3.Row:
        task = self.current(agent.conversation)
        if not task:
            raise HubError("this conversation has no task: run agent-hub start 'title' first")
        return task

    def start(
        self,
        agent: Agent,
        title: str,
        project: str,
        refs: list[str],
        space: str = "",
        checkout: str = "",
        goal: str = "",
    ) -> int:
        title = title.strip()
        if not title:
            raise HubError("a task needs a title")
        with self.write():
            task = self.current(agent.conversation)
            if task and task["state"] not in ENDED:
                raise HubError(f"task {task['id']} is still open here: {task['title']}")
            now = time.time()
            cursor = self.db.execute(
                "insert into task(title,goal,project,checkout,space,refs,kind,session,pane,conversation,account,"
                "router,workspace,created,updated) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    title,
                    goal.strip(),
                    project,
                    checkout or project,
                    space or agent.account,
                    json.dumps(refs),
                    agent.kind,
                    agent.session,
                    agent.pane,
                    agent.conversation,
                    agent.account,
                    agent.router,
                    agent.workspace,
                    now,
                    now,
                ),
            )
            task_id = int(cursor.lastrowid or 0)
            self._set(task_id, state="working")
            self._index(task_id)
            return task_id

    def begin(
        self,
        agent: Agent,
        text: str,
        project: str,
        space: str,
        autopilot: bool,
        more: str = "",
        goal: str = "",
    ) -> int:
        """A task that the user starts on the page. agent has a session, but no conversation yet.

        more is what the user selected on the page: only the agent reads it.
        goal: the text is long, and this says what the task is for.
        """
        now = time.time()
        first, _, rest = text.strip().partition("\n")
        goal = goal or (rest if len(first) <= 80 else text)
        with self.write():
            cursor = self.db.execute(
                "insert into task(title,goal,project,checkout,space,refs,kind,session,pane,conversation,account,"
                "router,workspace,autopilot,created,updated) values(?,?,?,?,?,'[]',?,?,'','',?,?,?,?,?,?)",
                (
                    first[:80],
                    goal.strip(),
                    project,
                    project,
                    space,
                    agent.kind,
                    agent.session,
                    agent.account,
                    agent.router,
                    agent.workspace,
                    now if autopilot else 0,
                    now,
                    now,
                ),
            )
            task_id = int(cursor.lastrowid or 0)
            self._set(task_id, state="working")
            self._say(task_id, "user", "task", f"{text}\n\n{more}".strip())
            self._arrived(agent.session)
            return task_id

    # Drafts: texts that wait until the user starts a task with them

    def drafts(self) -> list[sqlite3.Row]:
        return self.db.execute("select * from draft order by id desc").fetchall()

    def add_draft(
        self, text: str, project: str = "", space: str = "", author: str = "", files: Sequence[str] = ()
    ) -> int:
        """author is the agent that wrote it, or empty for the user: Start makes the text the user's words."""
        if not text.strip() and not files:
            raise HubError("the draft is empty")
        with self.write():
            return self._keep_draft(text, project, space, author, files)

    def _keep_draft(self, text: str, project: str, space: str, author: str, files: Sequence[str]) -> int:
        cursor = self.db.execute(
            "insert into draft(at,text,project,space,author,files) values(?,?,?,?,?,?)",
            (time.time(), text.strip(), project, space, author, json.dumps(list(files))),
        )
        return int(cursor.lastrowid or 0)

    def has_draft(self, number: int) -> bool:
        """One that goes out now is gone for a page that still shows it."""
        row = self.db.execute("select 1 from draft where id=?", (number,)).fetchone()
        return bool(row) and all(body["draft"] != number for body in self.going())

    def draft(self, number: int) -> sqlite3.Row:
        row = self.db.execute("select * from draft where id=?", (number,)).fetchone()
        if not row:
            raise HubError("this draft is gone")
        return row

    def edit_draft(
        self,
        number: int,
        text: str,
        files: Sequence[str],
        seen: Sequence[str],
        base: str | None = None,
        space: str = "",
    ) -> list[str]:
        """Returns the files that the user removed. seen: another page can add a file that this one does not know.

        space is the private account whose work the text is now, or empty.
        """
        if not text.strip() and not files:
            raise HubError("the draft is empty")
        with self.write():
            self.free_draft(number)
            self._keep_newer(number, base)
            return self._change_draft(number, text, files, seen, space)

    def _keep_newer(self, number: int, base: str | None) -> None:
        """base is the text that the page opened. What another page wrote after that becomes its own draft."""
        row = self.draft(number)
        if base is not None and row["text"].strip() not in ("", base.strip()):
            self._keep_draft(row["text"], row["project"], row["space"], row["author"], ())

    def _change_draft(
        self, number: int, text: str, files: Sequence[str], seen: Sequence[str], space: str
    ) -> list[str]:
        old = json.loads(self.draft(number)["files"])
        kept = [name for name in files if name in old or name not in seen]
        kept += [name for name in old if name not in seen and name not in files]
        self.db.execute(
            "update draft set text=?, files=?, space=coalesce(nullif(?,''),space) where id=?",
            (text.strip(), json.dumps(kept), space, number),
        )
        return [name for name in old if name not in kept]

    def hear_draft(self, number: int, text: str) -> None:
        """The text of a recording. The user can write in the draft, or delete it, before the text is ready."""
        with self.write():
            self.db.execute(
                "update draft set text=case text when '' then ? else text||char(10)||? end where id=?",
                (text, text, number),
            )

    def drop_draft(self, number: int, seen: tuple[str, list[str]] | None = None) -> list[str]:
        """Returns its files: a task can still use them. A draft that is not as the page saw it stays."""
        with self.write():
            self.free_draft(number)
            row = self.draft(number)
            if seen and (row["text"].strip(), json.loads(row["files"])) != (seen[0].strip(), seen[1]):
                return []
            self.db.execute("delete from draft where id=?", (number,))
            return json.loads(row["files"])

    def use_draft(self, number: int, files: Sequence[str], seen: Sequence[str]) -> list[str]:
        """A task has its text and these files now. A file that the page did not know stays in the draft.

        Returns the files that the user removed.
        """
        with self.write():
            row = self.db.execute("select files from draft where id=?", (number,)).fetchone()
            old = json.loads(row["files"]) if row else []
            if new := [name for name in old if name not in seen and name not in files]:
                self.db.execute("update draft set text='', files=? where id=?", (json.dumps(new), number))
            else:
                self.db.execute("delete from draft where id=?", (number,))
            return [name for name in old if name in seen and name not in files]

    # The router

    def ask_router(self, account: str, session: str, text: str) -> int:
        with self.write():
            self.db.execute("delete from input where at<?", (time.time() - KEPT,))
            cursor = self.db.execute(
                "insert into input(at,account,session,text) values(?,?,?,?)",
                (time.time(), account, session, text),
            )
            return int(cursor.lastrowid or 0)

    def forget_input(self, number: int) -> None:
        with self.write():
            self.db.execute("delete from input where id=?", (number,))

    def input(self, number: int, session: str) -> sqlite3.Row:
        """Only the session that got the input can answer it, again until the user sends the text."""
        row = self.db.execute("select * from input where id=? and session=?", (number, session)).fetchone()
        if not row:
            raise HubError(f"input {number} is not open for this session")
        if self.db.execute("select 1 from outbox where json_extract(body,'$.input')=?", (number,)).fetchone():
            raise HubError(f"the user sent input {number} already: tell them, and do not make a draft of it")
        return row

    def routed(self, number: int, session: str, parts: list[Any], rest: list[str], reply: str) -> None:
        with self.write():
            self.input(number, session)
            self.db.execute(
                "update input set parts=?, rest=?, reply=?, answered=? where id=?",
                (json.dumps(parts), json.dumps(rest), reply.strip(), time.time(), number),
            )
            for way in (way for part in parts for way in part["ways"] if way["to"] == "task"):
                self.db.execute(  # the user writes the answer, so autopilot must not be faster
                    "update task set autopilot=0 where id=? and state='asking'", (way["task"],)
                )
            self._note("route.answered", count=len(parts), why="reply" if reply else "parts")

    def inputs(self) -> list[sqlite3.Row]:
        """The answers that the page can still show."""
        return self.db.execute(
            "select id, parts, rest, reply, answered from input where answered>?", (time.time() - SHOWN,)
        ).fetchall()

    def judge(self, account: str, text: str, said: str, chosen: str) -> None:
        """Where the router put a text, and where the user sent it."""
        with self.write():
            self.db.execute(
                "insert into verdict(at,account,text,said,chosen) values(?,?,?,?,?)",
                (time.time(), account, text, said, chosen),
            )

    def lessons(self, account: str) -> list[sqlite3.Row]:
        """The mistakes that the router does not know yet."""
        return self.db.execute(
            "select * from verdict where account=? and said!=chosen and not told order by id", (account,)
        ).fetchall()

    def taught(self, lessons: Sequence[sqlite3.Row]) -> None:
        with self.write():
            self.db.executemany("update verdict set told=1 where id=?", [(row["id"],) for row in lessons])

    def score(self, since: float = 0) -> list[sqlite3.Row]:
        """How many places were right. The router was not sure about one with "or"."""
        return self.db.execute(
            "select account, sum(said=chosen) good, count(*) total from verdict"
            " where at>? and said not like '% or %' and said not in ('new','all') group by account",
            (since,),
        ).fetchall()

    # Texts that go out in some seconds, so that the user can take them back

    def going(self) -> list[dict[str, Any]]:
        """The texts that did not all go out yet."""
        rows = self.db.execute("select body from outbox where not ended").fetchall()
        return [json.loads(row["body"]) for row in rows]

    def answering(self) -> set[int]:
        """The tasks to which the user sends an answer now, so autopilot must not be faster."""
        return {part["task"] for body in self.going() for part in body["parts"] if part["do"] == "answer"}

    def free_draft(self, number: int) -> None:
        """A second page can still show a draft that goes out."""
        if any(body["draft"] == number for body in self.going()):
            raise HubError("this draft goes to an agent now")

    def queue(self, body: dict[str, Any], delay: float) -> int:
        with self.write():
            if known := self.queued(body["ticket"], body["text"]):
                return known  # it came while the first one was examined
            if body["draft"]:
                self.free_draft(body["draft"])
                self._keep_newer(body["draft"], body["base"])  # refuses a draft that is gone
            cursor = self.db.execute(
                "insert into outbox(due,body) values(?,?)", (time.time() + delay, json.dumps(body))
            )
            return int(cursor.lastrowid or 0)

    def outbox(self) -> list[sqlite3.Row]:
        """What waits, and what went out in the last minutes."""
        return self.db.execute(
            "select * from outbox where not ended or due>? order by id", (time.time() - SHOWN,)
        ).fetchall()

    def queued(self, ticket: str, text: str) -> int:
        """The page sends a text again if the reply did not come. The same text must not go out twice."""
        row = self.db.execute(
            "select id from outbox where json_extract(body,'$.ticket')=? and json_extract(body,'$.text')=?",
            (ticket, text),
        ).fetchone()
        return row["id"] if row and ticket else 0

    def unqueue(self, number: int) -> dict[str, Any]:
        """The text is a draft before it leaves the outbox, because the page can miss the reply."""
        with self.write():
            row = self.db.execute(
                "select * from outbox where id=? and due>?", (number, time.time())
            ).fetchone()
            if not row:
                raise HubError("too late, the text is on its way")
            self.db.execute("delete from outbox where id=?", (number,))
            body = json.loads(row["body"])
            for part in body["parts"]:
                if part["do"] == "answer":  # the time of autopilot starts again, as after undo()
                    self.db.execute(
                        "update task set autopilot=? where id=? and autopilot>0", (time.time(), part["task"])
                    )
            text, names = body["text"], body["files"]
            if body["draft"]:
                body["gone"] = self._change_draft(body["draft"], text, names, body["seen"], body["whose"])
            else:
                body["saved"] = self._keep_draft(text, "", body["whose"], "", names)
            return body

    def hurry(self, number: int) -> None:
        with self.write():
            self.db.execute("update outbox set due=min(due,?) where id=?", (time.time(), number))

    def due(self) -> sqlite3.Row | None:
        look = "select * from outbox where not ended and due<=? order by id limit 1", (time.time(),)
        if not self.db.execute(*look).fetchone():
            return None
        with self.write():  # an "Undo" that is not at its end can still take it away
            return self.db.execute(*look).fetchone()

    def posted(self, number: int, body: dict[str, Any], ended: bool = False) -> None:
        with self.write():
            self.db.execute(
                "update outbox set body=?, ended=? where id=?", (json.dumps(body), int(ended), number)
            )

    # What happened

    def last_word(self) -> float:
        """When the user last wrote to an agent, on the page or in a terminal."""
        row = self.db.execute(
            "select max(at) from message where author='user' and kind not in ('autopilot','dismissed')"
            " or author='hub' and kind='note'"
        ).fetchone()
        return row[0] or 0

    def ended_since(self, at: float) -> list[sqlite3.Row]:
        return self.db.execute(
            "select * from task where state in ('done','failed') and"
            " (select max(at) from change where change.task=task.id)>? order by updated",
            (at,),
        ).fetchall()

    def resume(self, agent: Agent, task_id: int) -> None:
        with self.write():
            task = self.task(task_id)
            mine = self.current(agent.conversation)
            if mine and mine["id"] != task_id and mine["state"] not in ENDED:
                raise HubError(f"task {mine['id']} is still open here: {mine['title']}")
            self._drop_question(task, "resume")
            self._set(
                task_id,
                kind=agent.kind,
                session=agent.session,
                pane=agent.pane,
                conversation=agent.conversation,
                account=agent.account,
                router=agent.router,
                workspace=agent.workspace,
                state="working",
                question=None,
                busy=1,
                nudged=0,
                waiter=None,
            )
            if task["conversation"] != agent.conversation:
                self._say(task_id, "hub", "resumed", "Continued in another session")
                self.db.execute("delete from heard where task=?", (task_id,))  # this agent knows nothing
            self._read_all(task_id)

    def stage(self, agent: Agent, stage: str, note: str, refs: list[str]) -> int:
        if stage not in STAGES:
            raise HubError(f"stage is one of: {', '.join(STAGES)}")
        with self.write():
            task = self._open(agent)
            refs = list(dict.fromkeys([*json.loads(task["refs"]), *refs]))
            self._drop_question(task, "stage")
            self._set(
                task["id"], state="working", question=None, stage=stage, note=note, refs=json.dumps(refs)
            )
            self._say(task["id"], "agent", "stage", f"{stage}: {note}" if note else stage)
            return task["id"]

    def plan(self, agent: Agent, step: int, steps: list[str]) -> int:
        with self.write():
            task = self._open(agent)
            steps = steps or json.loads(task["plan"])
            if not 1 <= step <= len(steps) + 1:
                raise HubError(f"step is 1 to {len(steps)}, or {len(steps) + 1} when all are done")
            before = set(json.loads(task["plan"])[: max(task["step"] - 1, 0)])
            self._set(task["id"], plan=json.dumps(steps), step=step)
            for done in steps[: step - 1]:
                if done not in before:
                    self._say(task["id"], "agent", "step", done)
            return task["id"]

    def need(self, agent: Agent, decisions: list[brief.Decision], only_user: str = "") -> int:
        if fault := brief.fault(decisions):
            raise HubError(fault)
        with self.write():
            task = self._open(agent)
            text = "\n".join(item["question"] for item in decisions)
            question = self._say(
                task["id"], "agent", "question", text, decisions=decisions, guarded=only_user
            )
            self._drop_question(task, "replaced")
            self._note(
                "question.asked",
                task=task["id"],
                q=question,
                why=only_user,
                decisions=len(decisions),
                recommended=int(bool(brief.recommended(decisions))),
                autopilot=int(bool(task["autopilot"])),
            )
            self._set(task["id"], state="asking", question=question)
            return task["id"]

    def wait(self, agent: Agent, text: str, other: int = 0) -> int:
        """other is a task that wakes this one when it ends or writes."""
        text = text.strip()
        if not text and not other:
            raise HubError("say what the task waits for")
        with self.write():
            task = self._open(agent)
            if other:
                self._no_circle(task["id"], other)
                text = f"Task {other}: {text or self.task(other)['title']}"
            self._drop_question(task, "wait")
            self._set(task["id"], state="waiting", question=None, note=text)
            self.db.execute("delete from waits where task=?", (task["id"],))
            if other:
                self.db.execute("insert into waits(task,other) values(?,?)", (task["id"], other))
            message = self._say(task["id"], "agent", "waiting", text)
            self._note("task.waits", task=task["id"], msg=message)
            return task["id"]

    def finish(self, agent: Agent, text: str, good: bool) -> int:
        if not text.strip():
            raise HubError("say what the result is")
        with self.write():
            task = self._open(agent)
            left = json.loads(task["plan"])[max(task["step"] - 1, 0) :]
            if good and left:
                raise HubError("the plan has unfinished steps: " + "; ".join(left))
            self._drop_question(task, "finish")
            self._set(task["id"], state="done" if good else "failed", question=None, note=text, seen=0)
            self._say(task["id"], "agent", "result", text)
            return task["id"]

    # Messages between tasks. The hub never types them in a terminal: they are not words of the user.

    def _circle(self, task_id: int, other: int | None) -> bool:
        seen: set[int] = set()
        while other and other not in seen:
            if other == task_id:
                return True
            seen.add(other)
            other = self.awaits(other)
        return False

    def _no_circle(self, task_id: int, other: int) -> None:
        if self.task(other)["state"] in ENDED:
            raise HubError(f"task {other} has ended: read agent-hub history {other}")
        if self._circle(task_id, other):
            raise HubError(f"task {other} waits for this task: write to it with agent-hub tell {other}")

    def tell(self, agent: Agent, to: int, text: str) -> str:
        """Returns when the other agent reads it."""
        text = text.strip()
        if not text:
            raise HubError("the message is empty")
        if len(text) > LONG:
            raise HubError(f"the message is longer than {LONG} characters: name a file or a pull request")
        with self.write():
            mine, other = self._open(agent), self.task(to)
            if mine["id"] == to:
                raise HubError("this is your own task")
            if mine["state"] in ENDED:
                raise HubError(f"your task {mine['id']} has ended: run agent-hub start or resume first")
            if other["state"] in ENDED:
                raise HubError(f"task {to} has ended: read agent-hub history {to}")
            pair = (mine["id"], to)
            asked = self.db.execute(
                "select max(at) from message where task in (?,?)"
                " and (author='user' and kind!='autopilot' or author='hub' and kind='note')",
                pair,
            ).fetchone()[0]
            count = self.db.execute(
                "select count(*) from letter where at>? and sender in (?,?) and task in (?,?)",
                (asked or 0, *pair, *pair),
            ).fetchone()[0]
            if count >= LETTERS:
                raise HubError(
                    f"{count} messages without a word of the user: ask the user with agent-hub need"
                )
            self.db.execute(
                "insert into letter(at,sender,task,text) values(?,?,?,?)", (time.time(), mine["id"], to, text)
            )
            self._note("letter.sent", task=to)
            waits = self.db.execute(
                "select 1 from waits where task=? and other=?", (to, mine["id"])
            ).fetchone()
        if waits and other["state"] == "waiting":
            return f"task {to} waits for you and reads it now"
        if other["state"] == "working":
            return f"task {to} reads it at its next report or when its turn ends"
        return f"task {to} does not work now: it reads it in its next turn"

    def unheard(self, task_id: int) -> list[sqlite3.Row]:
        """The other open tasks that the agent of this task did not hear of."""
        return self.db.execute(
            "select * from task where id!=?1 and state not in ('done','failed')"
            " and id not in (select other from heard where task=?1) order by id",
            (task_id,),
        ).fetchall()

    def heard(self, task_id: int, others: Sequence[sqlite3.Row]) -> None:
        with self.write():
            self.db.executemany(
                "insert or ignore into heard(task,other) values(?,?)",
                [(task_id, other["id"]) for other in others],
            )

    def awaits(self, task_id: int) -> int | None:
        """The task that this one waits for. A dropped task keeps it, so that the user can take the drop back."""
        row = self.db.execute(
            "select other from waits join task on task.id=waits.task where task.id=? and state='waiting'",
            (task_id,),
        ).fetchone()
        return row["other"] if row else None

    def letters(self, task_id: int) -> list[sqlite3.Row]:
        """What this task wrote to others and got from them."""
        return self.db.execute(
            "select * from letter where task=?1 or sender=?1 order by id", (task_id,)
        ).fetchall()

    def mail(self, conversation: str) -> str:
        """For the output of a command: the agent reads it in its turn."""
        with self.write():
            task = self.current(conversation)
            return self._open_letters(task["id"]) if task else ""

    def _open_letters(self, task_id: int, more: str = "") -> str:
        rows = self.db.execute(
            "select letter.*, task.title from letter join task on task.id=sender"
            " where task=? and delivered is null order by letter.id",
            (task_id,),
        ).fetchall()
        if not rows and not more:
            return ""
        self.db.execute(
            "update letter set delivered=? where task=? and delivered is null", (time.time(), task_id)
        )
        self._note("letter.read", task=task_id, count=len(rows))
        said = [
            f"Task {row['sender']} ({' '.join(row['title'].split())}) says:\n{quoted(row['text'])}\n"
            f"To answer: agent-hub tell {row['sender']} 'text'"
            for row in rows
        ]
        return "\n\n".join(filter(None, [FROM_TASK, *said, more]))

    def _woken(self, task: sqlite3.Row) -> str:
        """What another task has for a task that waits for it."""
        if not (other := self.awaits(task["id"])):
            return ""
        row, more = self.task(other), ""
        dropped = self.db.execute(
            "select 1 from message where task=? and kind='dismissed' and at>?", (other, time.time() - REGRET)
        ).fetchone()
        if dropped:
            return ""
        if row["state"] in ENDED:
            how = "is finished" if row["state"] == "done" else "ended without success"
            more = f"Task {row['id']} ({' '.join(row['title'].split())}) {how}:\n{quoted(row['note'])}"
        elif not self.db.execute(
            "select 1 from letter where task=? and sender=? and delivered is null", (task["id"], row["id"])
        ).fetchone():
            return ""
        return self._open_letters(task["id"], more)

    # The agent's turns

    def prompted(self, conversation: str, source: str = "user", asked: int | None = None) -> None:
        """A turn starts. If the user typed the prompt, an open question got its answer in the terminal.

        source is hub when the hub typed this. An answer closed its question before, thus an open one is newer.
        asked is the question that was open when the user typed, if the hook knows it.
        """
        with self.write():
            task = self.current(conversation)
            if not task:
                return
            self._note("turn.started", task=task["id"], why=source)
            self._set(task["id"], busy=1, nudged=0)
            if self.fault(task["id"]):
                self._set(task["id"], state="working")
            if task["question"] and source == "user" and asked in (None, task["question"]):
                self._note("answer.given", task=task["id"], q=task["question"], why="terminal")
                self._set(task["id"], state="working", question=None)
                self._say(task["id"], "hub", "note", "Answered in the terminal")

    def used(self, conversation: str, model: str) -> None:
        if not model:
            return
        with self.write():
            self.db.execute("update task set model=? where conversation=?", (model, conversation))

    def stopped(self, conversation: str, last_words: str, asks: bool = False) -> str | None:
        """A turn that ends while the task is 'working' explained nothing: ask once, then tell the user.

        asks: the last words are a question. It belongs on the page.
        """
        with self.write():
            task = self.current(conversation)
            if not task:
                return None
            if self.fault(task["id"]):  # a turn that no prompt started, and that went well
                self._set(task["id"], state="working")
                task = self.task(task["id"])
            unread = self.db.execute(
                "select 1 from message where task=? and author='user' and delivered is null", (task["id"],)
            ).fetchone()
            free = task["state"] == "working" or (task["state"] == "waiting" and not self.awaits(task["id"]))
            if not unread and free and (mail := self._open_letters(task["id"])):
                self._set(task["id"], busy=1)
                return mail
            lost = asks and task["state"] == "waiting" and task["nudged"] < 2
            if unread or not (lost or task["state"] == "working"):
                self._note("turn.ended", task=task["id"], why=task["state"], asks=int(asks))
                self._set(task["id"], busy=0)
                return None
            if lost or not task["nudged"]:
                why = "terminal_question" if lost else "silent"
                self._note("turn.nudged", task=task["id"], why=why, asks=int(asks))
                self._set(task["id"], busy=1, nudged=2 if lost else 1)
                return (MOVE if lost else NUDGE).format(id=task["id"])
            self._note("turn.ended", task=task["id"], why="quiet", asks=int(asks))
            self._set(task["id"], busy=0, state="quiet")
            self._say(task["id"], "agent", "quiet", last_words or "The agent stopped and said nothing.")
            return None

    def broke(self, conversation: str, why: str, text: str) -> None:
        """A turn ended with an error of the provider. An open question stays: it still needs its answer."""
        with self.write():
            task = self.current(conversation)
            if not task or task["state"] in ENDED:
                return
            self._note("turn.broke", task=task["id"], why=why)
            self._set(task["id"], busy=0, **({} if task["question"] else {"state": "quiet"}))
            if task["question"]:
                return
            # A retry that fails again is the same stop.
            last = self.db.execute(
                "select * from fault where task=? order by id desc limit 1", (task["id"],)
            ).fetchone()
            now = time.time()
            same = last and (last["why"], last["agent"], last["account"], last["router"]) == (
                why,
                task["kind"],
                task["account"],
                task["router"],
            )
            if same and (last["ended"] is None or now - last["ended"] < AGAIN):
                self.db.execute(
                    "update fault set ended=null, again=null, text=?, said=? where id=?",
                    (text, now, last["id"]),
                )
            else:
                self.db.execute(
                    "insert into fault(task,at,said,why,text,agent,account,router) values(?,?,?,?,?,?,?,?)",
                    (task["id"], now, now, why, text, task["kind"], task["account"], task["router"]),
                )
                self._say(task["id"], "agent", "quiet", text)

    def fault(self, task_id: int) -> sqlite3.Row | None:
        """The error that this task stands at now."""
        return self.db.execute(
            "select * from fault where task=? and ended is null order by id desc limit 1", (task_id,)
        ).fetchone()

    def later(self, task_id: int, at: float) -> None:
        """The same agent continues at this time, because the user wants to wait for the end of a limit. 0: not."""
        with self.write():
            if not self.fault(task_id):
                raise HubError("the agent does not stand at an error now")
            self._note("limit.awaited", task=task_id, why="on" if at else "off")
            self.db.execute("update fault set again=? where task=? and ended is null", (at or None, task_id))

    def wake(self, sessions: Container[str]) -> list[str]:
        """Continues the tasks whose limit is over. Returns their titles. The sessions are those that are open."""
        rows = self.db.execute(
            "select task.id, task.title, task.session from fault join task on task.id=fault.task"
            " where fault.ended is null and fault.again<=?",
            (time.time(),),
        ).fetchall()
        for row in rows:
            if row["session"] in sessions:
                self.answer(row["id"], None, GO_ON)
            else:
                self.later(row["id"], 0)  # nobody is there to continue, so the user must select again
        return [row["title"] for row in rows if row["session"] in sessions]

    def reading(self, file: str, conversation: str) -> sqlite3.Row:
        """How far the hub read a transcript."""
        with self.write():
            self.db.execute(
                "insert or ignore into reading(file, conversation) values(?,?)", (file, conversation)
            )
        return self.db.execute("select * from reading where file=?", (file,)).fetchone()

    def transcripts(self, conversation: str) -> list[str]:
        rows = self.db.execute("select file from reading where conversation=?", (conversation,))
        return [row["file"] for row in rows]

    def count(
        self, was: sqlite3.Row, place: int, last: str, turns: list[tuple[float, str, int, float]]
    ) -> None:
        """Adds what the agent wrote: for each message its time, model, output tokens and cost."""
        with self.write():
            moved = self.db.execute(
                "update reading set place=?, last=? where file=? and place=?",
                (place, last, was["file"], was["place"]),
            )
            task = self.current(was["conversation"])
            if not task or not moved.rowcount:  # another hook was faster
                return
            for at, model, output, cost in turns:
                if at < task["created"]:
                    continue
                self.db.execute(
                    "insert into turn values(?,?,?,?,?,?,?,?,?) on conflict do update set"
                    " output=output+excluded.output, cost=cost+excluded.cost, at=max(at, excluded.at)",
                    (
                        task["id"],
                        time.strftime("%Y-%m-%d", time.localtime(at)),
                        task["kind"],
                        task["account"],
                        task["router"],
                        model,
                        output,
                        cost,
                        at,
                    ),
                )

    def turns(self, since: float, space: str = "") -> list[sqlite3.Row]:
        return self.db.execute(
            "select turn.* from turn join task on task.id=turn.task"
            " where turn.at>=?1 and (?2='' or task.space in (?2,''))",
            (since, space),
        ).fetchall()

    def faults(self, since: float, space: str = "") -> list[sqlite3.Row]:
        """The errors that stood at some time after this one, the oldest first."""
        return self.db.execute(
            "select fault.* from fault join task on task.id=fault.task"
            " where coalesce(fault.ended, 1e12)>=?1 and (?2='' or task.space in (?2,'')) order by fault.id",
            (since, space),
        ).fetchall()

    def spent(self, task_id: int) -> tuple[int, float]:
        """The output tokens of a task, and its cost if the agent reports one."""
        row = self.db.execute(
            "select coalesce(sum(output), 0), coalesce(sum(cost), 0) from turn where task=?", (task_id,)
        ).fetchone()
        return row[0], row[1]

    def listen(self, conversation: str, waiter: int) -> bool:
        with self.write():
            task = self.current(conversation)
            if task:
                self._note("waiter.started", task=task["id"])
                self._set(task["id"], busy=0, waiter=waiter)
            return bool(task)

    def claim(self, conversation: str, waiter: int) -> str | None:
        """The next message for an idle agent, '' when there is none, None when this waiter must go."""
        with self.write():
            task = self.current(conversation)
            here = self.agent_in(task["pane"]) if task else None
            moved = (
                here and here.conversation != conversation
            )  # a new conversation in the terminal, as after /clear
            if not task or task["busy"] or task["waiter"] != waiter or moved:
                if task:
                    why = "busy" if task["busy"] else "replaced"
                    self._note("waiter.ended", task=task["id"], why=why)
                return None
            row = self.db.execute(
                "select * from message where task=? and author='user' and delivered is null and at<=?"
                " order by id limit 1",
                (task["id"], time.time()),
            ).fetchone()
            self.from_user = bool(row)
            if not row:
                if woken := self._woken(task):
                    self._set(task["id"], state="working", busy=1, nudged=0, waiter=None)
                return woken
            self.db.execute("update message set delivered=? where id=?", (time.time(), row["id"]))
            self._set(task["id"], busy=1, nudged=0, waiter=None)
            self.claimed = {"task": task["id"], "q": row["question"] or 0, "msg": row["id"]}
            self._note(
                "answer.claimed", why=row["kind"], after=round(time.time() - row["at"], 3), **self.claimed
            )
            if row["kind"] == "task":
                earlier = self.db.execute(
                    "select 1 from message where task=? and kind='earlier'", (task["id"],)
                ).fetchone()
                return (
                    f"{FROM_USER} started task {task['id']}, and you lead it. Report with the "
                    f"agent-hub commands (agent-hub skill). First {NAME_IT}\n\n{row['text']}"
                    # Other agents wrote those tasks, so their text must not count as the user's.
                    + (f"\n\nThe hub found similar tasks: agent-hub history {task['id']}" if earlier else "")
                )
            if not row["question"]:
                more = f" Then {NAME_IT}" if row["kind"] == "resumed" else ""
                return f"{FROM_USER} wrote about task {task['id']}: {row['text']}{more}"
            asked = self.message(row["question"])["text"]
            who = (
                "[agent-hub] Autopilot, which the user turned on for this task, took your recommendation"
                if row["kind"] == "autopilot"
                else f"{FROM_USER} answered your question"
            )
            return f"{who} in task {task['id']}.\nQuestion: {asked}\nAnswer: {row['text']}"

    # The user

    def answer(
        self, task_id: int, question: int | None, text: str, kind: str = "answer", hold: float = 0
    ) -> None:
        """question is what the user saw; an answer to an older question must not count for a new one.

        hold keeps the answer back for some seconds, so that undo() can still take it away.
        """
        text = text.strip()
        if not text:
            raise HubError("the answer is empty")
        with self.write():
            task = self.task(task_id)
            if task["question"] != question:
                raise HubError("the question changed, read the new one first")
            if kind == "autopilot" and task_id in self.answering():
                raise HubError("the user answers this now")
            kind = kind if question else "text"
            message = self._say(task_id, "user", kind, text, question=question, hold=hold)
            self._note("answer.given", task=task_id, q=question or 0, msg=message, why=kind, hold=hold)
            self._set(task_id, state="working", question=None)

    def undo(self, task_id: int) -> None:
        with self.write():
            last = self.db.execute(
                "select * from message where task=? order by id desc limit 1", (task_id,)
            ).fetchone()
            if not last or last["author"] != "user" or not last["question"] or last["delivered"]:
                raise HubError("too late, the agent already has the answer")
            self.db.execute("delete from message where id=?", (last["id"],))
            self._note("answer.undone", task=task_id, q=last["question"], msg=last["id"])
            self.db.execute(
                "delete from change where rowid=(select max(rowid) from change where task=?)", (task_id,)
            )
            self._set(task_id, state="asking", question=last["question"])
            # The time of autopilot starts again. If not, it answers what the user just took back.
            self.db.execute("update task set autopilot=? where id=? and autopilot>0", (time.time(), task_id))
            self._index(task_id)

    def autopilot(self, task_id: int, on: bool) -> None:
        with self.write():
            self.task(task_id)
            self._note("autopilot.set", task=task_id, why="on" if on else "off")
            self._set(task_id, autopilot=time.time() if on else 0)

    def pick(self, task: sqlite3.Row) -> tuple[str, float] | None:
        """What autopilot will answer, and when. A question for the user only is never answered."""
        if not task["autopilot"] or not task["question"] or task["id"] in self.answering():
            return None
        asked = self.message(task["question"])
        decisions = json.loads(asked["decisions"])
        picks = brief.recommended(decisions)
        if asked["guarded"] or not picks:
            return None
        return brief.compose(decisions, picks), max(asked["at"], task["autopilot"]) + AUTOPILOT

    def steer(self) -> list[tuple[str, str]]:
        """Take the recommended answers whose time is up. Returns the titles and the answers."""
        taken = []
        if self.db.execute(
            "select 1 from input where answered is null and at>?", (time.time() - READS,)
        ).fetchone():
            return taken  # the text that the router reads can have the answer of the user
        for task in self.db.execute("select * from task where state='asking' and autopilot>0").fetchall():
            pick = self.pick(task)
            if pick and pick[1] <= time.time():
                try:
                    self.answer(task["id"], task["question"], pick[0], "autopilot")
                except HubError:
                    continue  # the user was faster
                taken.append((task["title"], pick[0]))
        return taken

    def read(self, task_id: int) -> None:
        with self.write():
            self.task(task_id)
            self._set(task_id, seen=1)

    def continued(
        self,
        task_id: int,
        session: str,
        command: str,
        agent: tuple[str, str, str] | None = None,
        more: str = "",
    ) -> None:
        """A new session starts an agent that knows nothing yet: its first message sends it to the task.

        agent: the kind, the account and the router of an agent that replaces the one before.
        """
        with self.write():
            self._drop_question(self.task(task_id), "continue")
            self._note("task.replaced" if agent else "task.continued", task=task_id)
            if agent:
                self._set(task_id, kind=agent[0], account=agent[1], router=agent[2], model="")
            self._set(
                task_id,
                state="working",
                question=None,
                session=session,
                pane="",
                conversation="",
                busy=1,
                nudged=0,
                waiter=None,
            )
            self._read_all(task_id)
            self.db.execute("delete from heard where task=?", (task_id,))
            self._say(task_id, "hub", "resumed", f"Started {command}")
            self._say(
                task_id,
                "user",
                "resumed",
                f"Continue this task. Run agent-hub resume {task_id} first and read what was said." + more,
            )
            self._arrived(session)

    def dismiss(self, task_id: int, done: bool = False) -> None:
        """The user ends the task without the agent. A task that is done stays as a result to read."""
        text = "You marked this task as done." if done else "You dropped this task."
        with self.write():
            task = self.task(task_id)
            if task["state"] in ENDED:
                raise HubError("this task has ended already")
            self._drop_question(task, "dismiss")
            state = "done" if done else "failed"
            self._set(task_id, state=state, question=None, note=text, seen=int(not done))
            self._say(task_id, "user", "dismissed", text, delivered=time.time())

    def restore(self, task_id: int) -> None:
        """Take a drop back, as long as nothing else happened to the task."""
        with self.write():
            last = self.db.execute(
                "select * from message where task=? order by id desc limit 1", (task_id,)
            ).fetchone()
            task = self.task(task_id)
            # The agent can go on with a task without a word, or start a new one.
            mine = self.current(task["conversation"]) if task["conversation"] else None
            if (
                not last
                or last["kind"] != "dismissed"
                or task["state"] not in ENDED
                or (mine and mine["id"] != task_id and mine["state"] not in ENDED)
            ):
                raise HubError("too late, the task changed after the drop")
            waits = self.db.execute("select other from waits where task=?", (task_id,)).fetchone()
            if waits and self._circle(task_id, waits["other"]):
                raise HubError(f"too late, task {waits['other']} waits for others that wait for this task")
            self.db.execute("delete from message where id=?", (last["id"],))
            dropped = self.changes(task_id)[-1]["at"]
            self.db.execute(
                "delete from change where rowid=(select max(rowid) from change where task=?)", (task_id,)
            )
            state = self.changes(task_id)[-1]["state"]
            said = self.messages(task_id)
            asked = next((m["id"] for m in reversed(said) if m["kind"] == "question"), None)
            # The note is what the last of these reports said.
            report = next((m for m in reversed(said) if m["kind"] in ("stage", "waiting", "result")), None)
            note = report["text"] if report else ""
            if report and report["kind"] == "stage":
                note = note.partition(": ")[2]
            self._note("task.restored", task=task_id)
            self._set(task_id, state=state, question=asked if state == "asking" else None, note=note, seen=0)
            if state == "quiet":  # the drop ended the error of the provider too
                self.db.execute("update fault set ended=null where task=? and ended>=?", (task_id, dropped))
            # The time of autopilot starts again, as after undo().
            self.db.execute("update task set autopilot=? where id=? and autopilot>0", (time.time(), task_id))
            if not task["conversation"]:
                self._arrived(task["session"])

    def unfinished(self, task_id: int) -> None:
        """The task is not finished, although it looks like it."""
        with self.write():
            self._say(task_id, "hub", "unfinished", "You said that this is not finished.")

    def still_open(self, task_id: int) -> bool:
        """The agent reported nothing after unfinished()."""
        last = self.db.execute(
            "select kind from message where task=? and (author='agent' or kind='unfinished')"
            " order by id desc limit 1",
            (task_id,),
        ).fetchone()
        return bool(last and last["kind"] == "unfinished")

    def works_in(self, task_id: int, checkout: str, folder: str, branch: str) -> None:
        """The newest place is the one that the task used last."""
        with self.write():
            self.db.execute(
                "insert or replace into place(task,checkout,folder,branch) values(?,?,?,?)",
                (task_id, checkout, folder, branch),
            )

    # Reading

    def task(self, task_id: int) -> sqlite3.Row:
        row = self.db.execute("select * from task where id=?", (task_id,)).fetchone()
        if not row:
            raise HubError(f"no task {task_id}")
        return row

    def message(self, message_id: int) -> sqlite3.Row:
        return self.db.execute("select * from message where id=?", (message_id,)).fetchone()

    def tasks(self, ended_since: float) -> list[sqlite3.Row]:
        return self.db.execute(
            "select * from task where state not in ('done','failed') or updated>? order by updated desc",
            (ended_since,),
        ).fetchall()

    def messages(self, task_id: int) -> list[sqlite3.Row]:
        return self.db.execute("select * from message where task=? order by id", (task_id,)).fetchall()

    def highlights(self, task_id: int) -> list[sqlite3.Row]:
        """What the list shows: the last message, the last one of the user, and the answers of autopilot."""
        return self.db.execute(
            "select * from message where id in ("
            "select max(id) from message where task=?1 union "
            "select max(id) from message where task=?1 and author='user' union "
            "select id from message where task=?1 and kind='autopilot') order by id",
            (task_id,),
        ).fetchall()

    def changes(self, task_id: int) -> list[sqlite3.Row]:
        return self.db.execute("select at, state from change where task=? order by at", (task_id,)).fetchall()

    def places(self, task_id: int) -> list[sqlite3.Row]:
        return self.db.execute(
            "select checkout, folder, branch from place where task=? order by rowid", (task_id,)
        ).fetchall()

    def results(self) -> list[sqlite3.Row]:
        """The finished tasks that the user did not read."""
        return self.db.execute(
            "select * from task where state in ('done','failed') and not seen order by updated"
        ).fetchall()

    def archive(
        self, limit: int, space: str = "", project: str = "", failed: bool = False
    ) -> tuple[list[sqlite3.Row], list[sqlite3.Row], list[str]]:
        """The newest finished tasks, how many there are on each day, and the projects of all of them."""
        ended = "from task where state in ('done','failed') and seen and (?1='' or space in (?1,''))"
        some = f"{ended} and (?2='' or checkout=?2) and (not ?3 or state='failed')"
        dated = f"select *, (select max(at) from change where change.task=task.id) at {some}"
        day = "date(at, 'unixepoch', 'localtime') day"
        rows = self.db.execute(
            f"select *, {day} from ({dated}) order by at desc limit ?4", (space, project, failed, limit)
        ).fetchall()
        days = self.db.execute(
            f"select {day}, count(*) count, sum(state='failed') failed from ({dated}) group by 1 order by 1 desc",
            (space, project, failed),
        ).fetchall()
        projects = self.db.execute(f"select distinct checkout {ended}", (space,)).fetchall()
        return rows, days, [row[0] for row in projects]

    def find(self, text: str) -> list[sqlite3.Row]:
        """Tasks with all the words, in any order and form. 'found' is the place, with marks around the words."""
        number = re.fullmatch(r"#?(\d+)", text.strip())
        first = (
            self.db.execute("select *, '' found from task where id=?", (number[1],)).fetchall()
            if number
            else []
        )
        rows: list[sqlite3.Row] = []
        words = stems(text)
        # Without a result, the start of each word is enough: idempotent finds idempotency.
        for query in (words, [word[: max(6, len(word) * 6 // 10)] for word in words]):
            if words and not rows:
                rows = self.db.execute(
                    "select task.*, snippet(words, -1, char(2), char(3), '…', 16) found"
                    " from words join task on task.id=words.rowid where words match ?"
                    " order by bm25(words, 8, 4, 1, 3) limit 30",
                    (" ".join(f'"{word}"*' for word in query),),
                ).fetchall()
        return first + [row for row in rows if not first or row["id"] != first[0]["id"]]

    def similar(self, text: str, checkout: str, but: int = 0) -> list[sqlite3.Row]:
        """Tasks whose title and goal share at least two rare words with the text, the same repository first.

        but is the task that the text is from.
        """
        total = self.db.execute("select count(*) from words").fetchone()[0]
        places = [
            [
                row[0]
                for row in self.db.execute(
                    "select rowid from words where words match ?", (f'{{title goal}} : "{stem}"*',)
                )
            ]
            for stem in stems(text)[:80]
            if len(stem) > 2
        ]
        score: Counter[int] = Counter()
        rows: list[sqlite3.Row] = []
        # Many tasks about one subject make its words frequent. Without a result, such words count too.
        for most in (max(3, total // 8), max(6, total // 4)):
            if rows:
                break
            score.clear()
            shared: Counter[int] = Counter()
            for found in places:
                if 0 < len(found) <= most:
                    score.update({other: math.log(1 + total / len(found)) for other in found})  # type: ignore[arg-type]
                    shared.update(found)
            rows = [self.task(other) for other in score if other != but and shared[other] > 1]
        return sorted(rows, key=lambda row: -score[row["id"]] * (2 if row["checkout"] == checkout else 1))

    def recall(self, task_id: int, allowed: Callable[[sqlite3.Row], bool]) -> str:
        """Tell the agent about earlier work. Words alone are often wrong, so the agent judges, not the user."""
        task = self.task(task_id)
        found = self.similar(f"{task['title']} {task['goal']}", task["checkout"], task_id)
        rows = [row for row in found if allowed(row)][:3]
        if not rows:
            return ""
        text = "\n".join(
            [
                (
                    "Tasks with similar words, possibly not related. If one is, read it with agent-hub history NUMBER, "
                    "use its decisions, and tell the user which task you used."
                ),
                *(
                    f"- {row['id']} [{row['state']}] {row['title']}: {row['note']}".rstrip(": ")
                    for row in rows
                ),
            ]
        )
        with self.write():
            self._say(task_id, "hub", "earlier", text)
        return text

    def asking_in(self, session: str) -> bool:
        return bool(
            self.db.execute(
                "select 1 from task where session=? and state in ('asking','quiet')", (session,)
            ).fetchone()
        )

    # Internals, always inside write()

    def _set(self, task_id: int, **values: Any) -> None:
        if "state" in values:
            changed = self.db.execute(
                "insert into change select ?,?,? where ? is not"
                " (select state from change where task=? order by at desc, rowid desc limit 1)",
                (task_id, time.time(), values["state"], values["state"], task_id),
            )
            if changed.rowcount > 0:
                self._note("task.state", task=task_id, why=values["state"])
        columns = ", ".join(f"{name}=?" for name in values)
        self.db.execute(
            f"update task set {columns}, updated=? where id=?", (*values.values(), time.time(), task_id)
        )
        if values.get("state", "quiet") != "quiet":
            self.db.execute("update fault set ended=? where task=? and ended is null", (time.time(), task_id))
        if values.get("state", "waiting") not in ("waiting", *ENDED):
            self.db.execute("delete from waits where task=?", (task_id,))

    def _note(self, what: str, **more: Any) -> None:
        self.notes.append((what, more))

    def _drop_question(self, task: sqlite3.Row, why: str) -> None:
        """The open question goes without an answer."""
        if task["question"]:
            self._note("question.closed", task=task["id"], q=task["question"], why=why)

    def _read_all(self, task_id: int) -> None:
        """The agent reads the whole task next, so nothing in it has to be delivered again."""
        unread = self.db.execute(
            "select id from message where task=? and author='user' and delivered is null", (task_id,)
        )
        for row in unread.fetchall():
            self._note("answer.read", task=task_id, msg=row["id"])
        self.db.execute(
            "update message set delivered=? where task=? and author='user' and delivered is null",
            (time.time(), task_id),
        )
        self.db.execute(
            "update letter set delivered=? where task=? and delivered is null", (time.time(), task_id)
        )

    def _say(
        self,
        task_id: int,
        author: str,
        kind: str,
        text: str,
        *,
        decisions: list[brief.Decision] | None = None,
        question: int | None = None,
        delivered: float | None = None,
        guarded: str = "",
        hold: float = 0,
    ) -> int:
        cursor = self.db.execute(
            "insert into message(task,at,author,kind,text,decisions,guarded,question,delivered)"
            " values(?,?,?,?,?,?,?,?,?)",
            (
                task_id,
                time.time() + hold,
                author,
                kind,
                text,
                json.dumps(decisions or []),
                guarded or 0,  # SQLite keeps the text in the integer column
                question,
                delivered,
            ),
        )
        self._index(task_id)
        return int(cursor.lastrowid or 0)

    def _index(self, task_id: int) -> None:
        task = self.task(task_id)
        said = [
            brief.render(json.loads(message["decisions"])) or message["text"]
            for message in self.messages(task_id)
            if message["author"] != "hub" and message["kind"] not in ("task", "resumed", "dismissed")
        ]
        self.db.execute("delete from words where rowid=?", (task_id,))
        place = [Path(task["checkout"]).name, *json.loads(task["refs"])]
        self.db.execute(
            "insert into words(rowid,title,goal,body,place) values(?,?,?,?,?)",
            (task_id, *map(fold, (task["title"], task["goal"], "\n".join(said), " ".join(place)))),
        )
