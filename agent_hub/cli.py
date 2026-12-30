"""The agent-hub command."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sqlite3
import sys
import threading
import time
import urllib.request
from pathlib import Path

from agent_hub import __version__, brief, config, doctor, hooks, log, phone, term, trace
from agent_hub.install import install
from agent_hub.server import PORT, Hub, server
from agent_hub.store import ONLY_USER, STAGES, Agent, HubError, Store, database

NAME = "agent-hub"
WORDS = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*( [A-Za-z0-9][A-Za-z0-9-]*){1,3}")
URL = f"http://127.0.0.1:{PORT}/"


def home(root: Path) -> Path:
    """Homebrew deletes the folder of a version on update; its opt link always leads to the current one."""
    parts = root.parts
    if "Cellar" not in parts:
        return root
    at = parts.index("Cellar")
    return Path(*parts[:at], "opt", parts[at + 1], *parts[at + 3 :])


LAUNCHER = home(Path(__file__).resolve().parents[1]) / "bin/agent-hub"


def caller(store: Store) -> Agent:
    pane = os.environ.get("AGTERM_PANE_ID", "")
    known = store.agent_in(pane)
    conversation = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if known and (known.kind != "claude" or known.conversation == conversation):
        return known
    agent = hooks.here("claude", conversation or "")
    if not agent:
        raise HubError(
            "run this from Claude Code or Pi in an agterm pane; "
            "a Pi started before agent-hub was installed needs /reload"
        )
    return agent


def readable(rows, store: Store) -> list:
    """The user at a terminal reads every task, an agent only those that are open to its account."""
    if sys.stdout.isatty():
        return list(rows)
    agent, accounts = caller(store), config.load()
    return [row for row in rows if not accounts.closed(row, agent)]


def one(task: int, store: Store):
    row = store.task(task)
    if not readable([row], store):
        raise HubError(f"task {task} is {row['space']}, and this agent runs on another account")
    return row


def show(row, store: Store, full: bool) -> str:
    refs = " ".join(json.loads(row["refs"]))
    head = f"task {row['id']} [{row['state']}] {row['title']} ({row['space']}, {row['project']}) {refs}"
    head = head.rstrip()
    if not full:
        return f"{head}\n  {row['stage']}: {row['note']}".rstrip(": \n")
    lines = [head, f"Goal: {row['goal']}"] if row["goal"] else [head]
    for message in store.messages(row["id"]):
        at = time.strftime("%m-%d %H:%M", time.localtime(message["at"]))
        text = brief.render(json.loads(message["decisions"])) or message["text"]
        lines.append(f"{at} {message['author']} {message['kind']}: {text}")
    return "\n".join(lines)


def serving() -> str:
    """The version of the server that answers, or nothing."""
    try:
        with urllib.request.urlopen(URL + "api/version", timeout=1) as reply:
            return json.load(reply)[NAME]
    except (OSError, ValueError, KeyError, TypeError):  # OSError has the errors of urllib
        return ""


def becomes(version: str) -> bool:
    for _ in range(50):
        if serving() == version:
            return True
        time.sleep(0.1)
    return False


def updated() -> bool:
    """Homebrew moves the opt link when the files of the new version are complete."""
    try:
        return f'"{__version__}"' not in (LAUNCHER.parents[1] / "agent_hub/__init__.py").read_text()
    except OSError:
        return False


def follow_updates(hub: Hub, port: int) -> None:
    """Become the server of an installed update. The process stays, so agterm keeps the session and its page."""
    while not updated():
        time.sleep(2)
    with hub.view.acting:  # no action of the user in agterm is half done
        log.write("server.updating")
        hub.view.stop()
        os.execv(sys.executable, [sys.executable, str(LAUNCHER), "serve", "--port", str(port)])


def log_thread_faults() -> None:
    """A thread of the server that dies says so only in a terminal that nobody reads."""
    print_it = threading.excepthook

    def hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_value:
            log.failed("server.error", args.exc_value)
        print_it(args)

    threading.excepthook = hook


def open_hub() -> None:
    session = next((key for key, node in term.sessions().items() if node["name"] == NAME), None)
    if session and serving() not in ("", __version__):
        term.ctl("session", "close", "--target", session)
        if not becomes(""):
            raise HubError(f"the server of the old version does not stop; close the {NAME} session")
        session = None
    if not session:
        command = shlex.join([sys.executable, str(LAUNCHER), "serve"])
        session = term.ctl(
            "session",
            "new",
            "--name",
            NAME,
            f"--workspace-name={NAME}",
            "--create-workspace",
            "--cwd",
            str(Path.home()),
            "--no-select",
            "--command",
            command,
        ).strip()
    if not becomes(__version__):
        raise HubError(f"the server does not answer on {URL}; look at the {NAME} session")
    if not term.sessions()[session].get("htmlOverlays"):
        term.ctl("session", "overlay", "open", "--url", URL, "--js", "--chromeless", "--target", session)
    term.ctl("session", "select", "--target", session)


def rename(store: Store, agent: Agent, name: str) -> None:
    """Two words or more, thus never the name of the hub, by which open_hub() finds it."""
    task = store.current(agent.conversation)
    if not task:
        raise HubError("this conversation has no task: only the session of a task gets a name")
    if not WORDS.fullmatch(name) or len(name) > 32:
        raise HubError(
            f"'{name}' is not a good name: give 2 to 4 English words of the letters a to z, digits and hyphens, "
            f"at most 32 characters (this has {len(name)}), for example 'sign-in retry'"
        )
    term.ctl("session", "rename", name, "--target", task["session"])


def new(store: Store, text: str) -> int:
    """The draft of the user or of an agent. Only a folder where the page can start a task counts as its project."""
    accounts, folder = config.load(), config.checkout(os.getcwd())
    known = store.agent_in(os.environ.get("AGTERM_PANE_ID", ""))
    author = "claude" if os.environ.get("CLAUDE_CODE_SESSION_ID") else known.kind if known else ""
    project = folder if Path(folder) in accounts.folders_with_code() else ""
    space = accounts.owner(folder, []) or (known.account if known else "")
    number = store.add_draft(text, project, space, author)
    print(f"draft {number} is on the page")
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog=NAME, description="A task inbox over the agents in agterm.")
    root.add_argument("--version", action="version", version=__version__)
    sub = root.add_subparsers(dest="command", required=True)

    def add(name: str, text: str) -> argparse.ArgumentParser:
        return sub.add_parser(name, help=text, description=text)

    start = add("start", "Open a task for this conversation.")
    start.add_argument("title")
    start.add_argument("--goal", required=True, help="what this is and why, for a person who forgot it")
    start.add_argument("--ref", action="append", default=[], help="a Bead id, or an issue or PR URL")
    new = add("new", "Put a draft of a task on the page. The user starts it there.")
    new.add_argument("text", help="what must be done, or - for stdin")
    stage = add("stage", "Say what the work is at now.")
    stage.add_argument("stage", choices=STAGES)
    stage.add_argument("note", help="one sentence for the user")
    stage.add_argument("--ref", action="append", default=[], help="an issue or PR URL that is new")
    plan = add("plan", "Say which step is under way; steps are what the user can see done.")
    plan.add_argument("step", type=int, help="the current step, from 1; one past the last when all are done")
    plan.add_argument("steps", nargs="*", help="all steps, when they are new or changed")
    need = add("need", "Ask the user; then end the turn.")
    need.add_argument("question", nargs="?", default="")
    need.add_argument("answers", nargs="*", help="'answer (Recommended) :: what happens then'")
    need.add_argument("--context", default="", help="Markdown: what the user must know to decide")
    need.add_argument("--brief", help="a Markdown file with one or more decisions, or - for stdin")
    need.add_argument(
        "--only-user",
        choices=ONLY_USER,
        default="",
        help="autopilot must not answer, because of a "
        + "; ".join(f"{k}: {v}" for k, v in ONLY_USER.items()),
    )
    wait = add("wait", "Say what outside the task it waits for; then end the turn.")
    wait.add_argument("reason")
    finish = add("finish", "Hand in the result.")
    finish.add_argument("result")
    outcome = finish.add_mutually_exclusive_group(required=True)
    outcome.add_argument("--good", action="store_true")
    outcome.add_argument("--bad", action="store_true")
    name = add("name", "Name the agterm session of the task, so that the user finds it.")
    name.add_argument("name", help="2 to 4 English words, at most 32 characters: 'sign-in retry'")
    resume = add("resume", "Continue an earlier task in this conversation.")
    resume.add_argument("task", type=int)
    history = add("history", "Print a task, or find tasks by text.")
    history.add_argument("task", type=int, nargs="?")
    history.add_argument("--find")
    add("peers", "List the open tasks.")
    way = add("trace", "Show the way of each question and answer of a task, and where it stops.")
    way.add_argument("task", type=int)
    add("doctor", "Show what is not as it must be, and numbers for the last week. Ends with 1 if so.")
    phone_way = add("phone", "Examine if a paired iPhone can open the page. Ends with 1 if not.")
    phone_way.add_argument(
        "--allow", action="store_true", help="let the SSH server open localhost pages; asks for sudo"
    )
    add("open", "Show the hub in agterm.")
    serve = add("serve", "Run the server.")
    serve.add_argument("--port", type=int, default=PORT)
    add("install", "Add the hooks, the Pi extension and the skill.")
    add("claude-hook", "Internal: Claude Code hook.")
    add("on-status", "Internal: agterm status hook.")
    pi = add("pi-hook", "Internal: Pi extension.")
    pi.add_argument("action", choices=("start", "prompt", "stop", "listen"))
    pi.add_argument("conversation")
    pi.add_argument("model", nargs="?", default="")
    return root


def run(args: argparse.Namespace) -> int:
    if args.command == "install":
        install(LAUNCHER, config.load())
        return 0
    if args.command == "open":
        open_hub()
        return 0
    if args.command == "trace":  # reads only, thus also when the database cannot be written
        print(trace.report(args.task))
        return 0
    if args.command == "doctor":
        text, differences = doctor.report(PORT)
        print(text)
        return 1 if differences else 0
    if args.command == "phone":
        return phone.report(args.allow)
    store = Store()
    if args.command == "claude-hook":
        return hooks.claude(store)
    if args.command == "on-status":
        return hooks.on_status(store)
    if args.command == "pi-hook":
        return hooks.pi(store, args.action, args.conversation, args.model)
    if args.command == "serve":
        print(f"agent-hub on http://127.0.0.1:{args.port}/")
        hub = server(store, args.port)
        log.write("server.started", port=args.port)
        log_thread_faults()
        hub.view.start()
        threading.Thread(target=follow_updates, args=(hub, args.port), daemon=True).start()
        hub.serve_forever()
    if args.command == "peers":
        rows = readable(store.tasks(time.time()), store)
        print("\n".join(show(row, store, False) for row in rows) or "no open tasks")
        return 0
    if args.command == "history" and args.find:
        rows = readable(store.find(args.find), store)
        print(
            "\n".join(
                show(row, store, False)
                + ("\n  …" + " ".join(re.sub("[\2\3]", "", row["found"]).split()) if row["found"] else "")
                for row in rows
            )
            or "nothing found"
        )
        return 0
    if args.command == "history" and args.task:
        print(show(one(args.task, store), store, True))
        return 0
    if args.command == "new":
        return new(store, sys.stdin.read() if args.text == "-" else args.text)
    agent = caller(store)
    if args.command == "history":
        task = store.current(agent.conversation)
        print(show(task, store, True) if task else "this conversation has no task")
        return 0
    if args.command == "start":
        project = os.getcwd()
        accounts = config.load()
        space = accounts.owner(project, args.ref) or agent.account
        number = store.start(agent, args.title, project, args.ref, space, config.checkout(project), args.goal)
        print(f"task {number} is open")
        print(store.recall(number, lambda row: not accounts.closed(row, agent)))
    elif args.command == "resume":
        store.resume(agent, one(args.task, store)["id"])
        print(show(store.task(args.task), store, True))
    elif args.command == "stage":
        store.stage(agent, args.stage, args.note, args.ref)
    elif args.command == "plan":
        store.plan(agent, args.step, args.steps)
    elif args.command == "name":
        rename(store, agent, args.name)
    elif args.command == "need":
        if args.brief:
            try:
                text = sys.stdin.read() if args.brief == "-" else Path(args.brief).read_text()
            except OSError as error:
                raise HubError(f"cannot read the brief: {error}") from error
            decisions = brief.parse(text)
        else:
            decisions = [brief.decision(args.question, args.context, args.answers)]
        store.need(agent, decisions, args.only_user)
        print("asked; end your turn now, the answer starts the next one")
    elif args.command == "wait":
        store.wait(agent, args.reason)
    elif args.command == "finish":
        store.finish(agent, args.result, args.good)
        print("handed in")
    # The result shows what is left in git at these places. The agent can stand in a removed worktree.
    task, folder = store.current(agent.conversation), config.git(".", "rev-parse", "--show-toplevel")
    if task and folder:
        branch = config.git(folder, "branch", "--show-current")
        store.works_in(task["id"], config.checkout(folder), folder, branch)
    return 0


def locked_out(error: Exception) -> bool:
    """This process may not write the database."""
    if isinstance(error, sqlite3.OperationalError):
        return "readonly" in str(error) or "unable to open" in str(error)
    return isinstance(error, PermissionError) and str(error.filename).startswith(str(log.home()))


def main() -> int:
    args = parser().parse_args()
    log.by = {"serve": "server", "claude-hook": "hook", "pi-hook": "hook", "on-status": "status"}.get(
        args.command, "command"
    )
    try:
        return run(args)
    except (HubError, term.TerminalError) as error:
        what = "command.refused" if isinstance(error, HubError) else "command.error"
        log.failed(what, error, task=getattr(args, "task", 0) or 0, call=args.command)
        print(f"agent-hub: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        log.failed("command.error", error, call=args.command)
        if not locked_out(error):
            raise
        print(
            f"agent-hub: cannot write {trace.short(database())}: {error}. "
            "In the sandbox of an agent, run this command outside the sandbox.",
            file=sys.stderr,
        )
        return 1
