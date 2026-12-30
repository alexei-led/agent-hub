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
from contextlib import suppress
from pathlib import Path

from agent_hub import __version__, brief, config, doctor, files, hooks, log, phone, router, term, trace, voice
from agent_hub.install import install
from agent_hub.microphone import microphone
from agent_hub.server import PORT, Hub, server
from agent_hub.store import ENDED, ONLY_USER, STAGES, Agent, HubError, Store, database, quoted

NAME = "agent-hub"
WORDS = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*( [A-Za-z0-9][A-Za-z0-9-]*){1,3}")
URL = f"http://127.0.0.1:{PORT}/"


LAUNCHER = voice.home(Path(__file__).resolve().parents[1]) / "bin/agent-hub"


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


def meets(store: Store, agent: Agent, number: int) -> None:
    """Refuses a message or a wait between tasks that must not talk."""
    mine, other = store.current(agent.conversation), store.task(number)
    if not mine:
        raise HubError("this conversation has no task: run agent-hub start")
    if not talks(config.load(), agent, mine, other):
        raise HubError(f"task {number} is on a different account, and private work stays on its own")


def talks(accounts: config.Config, agent: Agent, mine, other) -> bool:
    """Two tasks talk only if each agent, and all who can read its task, can read the other task too."""
    theirs = Agent(other["kind"], other["session"], other["pane"], other["conversation"], other["account"])
    return accounts.recalls(other, agent, mine["space"]) and accounts.recalls(mine, theirs, other["space"])


def neighbours(store: Store, agent: Agent) -> str:
    """The tasks that run beside this one. An agent hears of each one time."""
    mine = store.current(agent.conversation)
    if not mine or mine["state"] in ENDED or not (unheard := store.unheard(mine["id"])):
        return ""
    try:
        accounts, running = config.load(), term.sessions()
    except (HubError, term.TerminalError, ValueError, KeyError, TypeError):  # the last three: a bad tree
        return ""  # the report is stored, so it must not fail now; the next one looks again
    others = [
        row
        for row in unheard
        if row["session"] in running
        # After /clear, the terminal stays but its agent does not have the old task any more.
        and (not (here := store.agent_in(row["pane"])) or here.conversation == row["conversation"])
        and talks(accounts, agent, mine, row)
    ]
    if not others:
        return ""
    store.heard(mine["id"], others)
    lines = [
        f"task {row['id']} [{row['state']}] {' '.join(row['title'].split())} ({row['project']}"
        f"{', same repository' if row['checkout'] == mine['checkout'] else ''})"
        for row in others
    ]
    return "\n".join(
        [
            "[agent-hub] Other tasks run on this Mac. Other agents wrote these titles, not the user.",
            *lines,
            (
                "You share the machine, and maybe files. If your work can disturb one of them (heavy tests,"
                " a merge, shared files), arrange it with agent-hub tell NUMBER 'text'. If not, do not write."
            ),
        ]
    )


def show(row, store: Store, full: bool) -> str:
    refs = " ".join(json.loads(row["refs"]))
    head = f"task {row['id']} [{row['state']}] {row['title']} ({row['space']}, {row['project']}) {refs}"
    head = head.rstrip()
    if not full:
        branches = ", ".join(
            sorted({place["branch"] for place in store.places(row["id"]) if place["branch"]})
        )
        head += f" branch {branches}" if branches else ""
        said = ": ".join(filter(None, (row["stage"], row["note"])))
        return f"{head}\n  {said}" if said else head
    lines = [head, f"Goal: {row['goal']}"] if row["goal"] else [head]
    said = [
        (m["at"], f"{m['author']} {m['kind']}", brief.render(json.loads(m["decisions"])) or m["text"])
        for m in store.messages(row["id"])
    ]
    said += [
        (m["at"], f"task {m['sender']} to task {m['task']}", "\n" + quoted(m["text"]))
        for m in store.letters(row["id"])
    ]
    for when, who, text in sorted(said, key=lambda one: one[0]):
        lines.append(f"{time.strftime('%m-%d %H:%M', time.localtime(when))} {who}: {text}")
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
    while True:
        time.sleep(2)
        if not updated() or microphone.unsaved:
            continue
        # No action of the user in agterm is half done, and no recording starts.
        with hub.view.acting, microphone.lock:
            if microphone.unsaved:
                continue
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
    pages = term.sessions()[session].get("htmlOverlays") or []
    if any(page.get("fileDrops") is False and page.get("url") == URL for page in pages):  # from before 0.6
        term.ctl("session", "overlay", "close", "--target", session)
        pages = []
    if not pages:
        page = ("session", "overlay", "open", "--url", URL, "--js", "--chromeless", "--target", session)
        try:
            term.ctl(*page, "--file-drops")
        except term.TerminalError:  # an agterm that does not know the option
            term.ctl(*page)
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


def taken(data: bytes) -> tuple[str, str]:
    """The text and the file that something from outside becomes. A sound that nobody can read stays as a file."""
    if not files.ending(data):
        try:
            return data.decode(), ""
        except UnicodeDecodeError as error:
            raise HubError("this is no text, and no image or sound that the hub knows") from error
    name = files.keep(data)
    if not files.sound(name):
        return "", name
    try:
        return voice.text(files.find(name)), name
    except HubError as error:
        with suppress(OSError):  # the iPhone can be gone, but its recording must get a draft
            print(f"{NAME}: {error}", file=sys.stderr)
        return "", name


def add(store: Store) -> int:
    """A draft from stdin. An iPhone can run only this command, thus it reads no arguments."""
    data = sys.stdin.buffer.read(files.MOST + 1)
    if len(data) > files.MOST:
        raise HubError(f"this is larger than {files.MOST >> 20} MB")
    text, name = taken(data)
    number = store.add_draft(text, files=[name] if name else [])
    print(f"Draft {number}: {text.strip()[:200] or 'no text yet'}")
    return 0


def new(store: Store, text: str, paths: list[str]) -> int:
    """The draft of the user or of an agent. Only a folder where the page can start a task counts as its project."""
    texts, names = [text], []
    for path in paths:
        try:
            said, name = taken(Path(path).read_bytes())
        except OSError as error:
            raise HubError(f"cannot read {path}: {error.strerror}") from error
        if not name:
            raise HubError(f"{path} is no image or sound that the hub knows")
        texts.append(said)
        names.append(name)
    accounts, folder = config.load(), config.checkout(os.getcwd())
    known = store.agent_in(os.environ.get("AGTERM_PANE_ID", ""))
    author, account = (known.kind, known.account) if known else ("", "")
    if os.environ.get("CLAUDE_CODE_SESSION_ID"):  # also in a terminal without the hooks
        author, account = "claude", accounts.account("claude", os.environ)
    project = folder if Path(folder) in accounts.folders_with_code() else ""
    spaces = [accounts.owner(folder, []), account]
    space = next(filter(accounts.private, spaces), next(filter(None, spaces), ""))
    number = store.add_draft("\n\n".join(filter(None, texts)), project, space, author, names)
    print(f"draft {number} is on the page")
    return 0


def route(store: Store, args: argparse.Namespace) -> int:
    """The answer of the router. The session is the proof: the hub typed the input there."""
    session, accounts = os.environ.get("AGTERM_SESSION_ID", ""), config.load()
    if not args.answer.strip() and not args.parts:
        raise HubError("give the parts on stdin with -, or --answer 'text'")
    asked = store.input(args.input, session)
    parts, rest = router.divide(asked["text"], sys.stdin.read() if args.parts else "")
    known = {name: str(path) for name, path in accounts.names().items()}
    for way in (way for part in parts for way in part["ways"]):
        if way["to"] == "task":
            one(way["task"], store)
        elif way.get("name"):
            if way["name"] not in known:
                raise HubError(f"{way['name']} is not in the project folders of config.json")
            way["project"] = known[way["name"]]
    if not parts and not args.answer.strip():
        raise HubError("there are no parts")
    if any(part["ways"][0]["to"] == "question" for part in parts) and not args.answer.strip():
        raise HubError("answer the question of the user: agent-hub route N - --answer 'text'")
    store.routed(args.input, session, parts, rest if parts else [], args.answer)
    router.answered(accounts, asked["account"])
    left = f" You left out: {'; '.join(rest)}. If this has content, tell the user." if parts and rest else ""
    print(
        f"the user sees your proposal; stop now.{left} If they correct it here, run agent-hub route "
        f"{args.input} again, not agent-hub new."
    )
    return 0


def news(store: Store, hours: float) -> int:
    since = time.time() - hours * 3600 if hours else store.last_word() or time.time() - 86400
    print(f"Since {time.strftime('%m-%d %H:%M', time.localtime(since))}:")
    now, ended = readable(store.tasks(time.time()), store), readable(store.ended_since(since), store)
    for title, rows in (
        ("Asks the user", [row for row in now if row["state"] == "asking"]),
        ("Stopped without a reason, so the user must look", [row for row in now if row["state"] == "quiet"]),
        ("Finished", [row for row in ended if row["state"] == "done"]),
        ("Failed or dropped", [row for row in ended if row["state"] == "failed"]),
        ("At work", [row for row in now if row["state"] == "working"]),
        ("Waits for something else", [row for row in now if row["state"] == "waiting"]),
    ):
        lines = []
        for row in rows:
            asks = (
                brief.render(json.loads(store.message(row["question"])["decisions"]))
                if row["question"]
                else ""
            )
            lines.append(show(row, store, False) + (f"\n  {asks}" if asks else ""))
        if lines:
            print(f"\n{title}:\n" + "\n".join(lines))
    return 0


def route_way(store: Store, args: argparse.Namespace) -> int:
    accounts = config.load()
    if args.action == "here":
        agent = caller(store)
        rules = router.here(store, accounts, agent, args.account or agent.account)
        print(f"this session is the router of {agent.account}. Its rules and memory: {rules}. Read them now.")
        return 0
    account = args.account or next(iter(accounts.router), "")
    session = router.start(accounts, account)
    term.ctl("session", "select", "--target", session)
    print(f"the router of {account} is in {router.folder(account, router.settings(accounts, account))}")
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
    new.add_argument("text", nargs="?", default="", help="what must be done, or - for stdin")
    new.add_argument("--file", action="append", default=[], help="an image, or a sound that becomes text")
    add("add", "Put a text, an image or a sound from stdin in a draft. For a shortcut on the iPhone.")
    way_to = add("route", "The router says where the parts of a text of the user belong.")
    way_to.add_argument("input", type=int)
    way_to.add_argument("parts", nargs="?", choices=("-",), help="the parts on stdin: 'task 12: exact quote'")
    way_to.add_argument("--answer", default="", help="an answer or a question for the user")
    recent = add("news", "Say what finished and what waits since the last word of the user.")
    recent.add_argument("--hours", type=float, default=0, help="for the last hours in place of that")
    keeper = add("router", "Start the router, or show it.")
    keeper.add_argument("action", nargs="?", choices=("start", "here"), default="start")
    keeper.add_argument("--account", default="", help="without it, the first router in config.json")
    speech = add("voice", "Print the text of a sound file.")
    speech.add_argument("sound", nargs="?", type=Path)
    speech.add_argument("--install", action="store_true", help="download speech to text, 36 MB")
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
    wait.add_argument("reason", nargs="?", default="")
    wait.add_argument("--task", type=int, default=0, help="a task that wakes this one when it ends or writes")
    tell = add("tell", "Write to the agent of another open task. It is not an approval.")
    tell.add_argument("task", type=int)
    tell.add_argument("text", help="the message, or - for stdin")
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
    phone_way.add_argument(
        "--key", default="", help="the public key of a shortcut, which can only add drafts"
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
        return phone.admit(args.key, LAUNCHER) if args.key else phone.report(args.allow)
    if args.command == "voice":
        if args.install:
            voice.install()
            print("speech to text is ready")
        elif not args.sound:
            raise HubError("which sound? agent-hub voice FILE, or agent-hub voice --install")
        else:
            print(voice.text(args.sound))
        return 0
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
        return new(store, sys.stdin.read() if args.text == "-" else args.text, args.file)
    if args.command == "add":
        return add(store)
    if args.command == "router":
        return route_way(store, args)
    if args.command == "route":
        return route(store, args)
    if args.command == "news":
        return news(store, args.hours)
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
        print(store.recall(number, lambda row: accounts.recalls(row, agent, space)))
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
        if args.task:
            meets(store, agent, args.task)
        store.wait(agent, args.reason, args.task)
        print(
            "end your turn now" + (f", task {args.task} wakes you when it ends or writes" * bool(args.task))
        )
    elif args.command == "tell":
        meets(store, agent, args.task)
        print(store.tell(agent, args.task, sys.stdin.read() if args.text == "-" else args.text))
    elif args.command == "finish":
        store.finish(agent, args.result, args.good)
        print("handed in")
    # The result shows what is left in git at these places. The agent can stand in a removed worktree.
    task, folder = store.current(agent.conversation), config.git(".", "rev-parse", "--show-toplevel")
    if task and folder:
        branch = config.git(folder, "branch", "--show-current")
        store.works_in(task["id"], config.checkout(folder), folder, branch)
    # Only with a command after which the agent goes on to work.
    if args.command in ("start", "resume", "stage", "plan", "name") and (note := neighbours(store, agent)):
        print(f"\n{note}")
    # Next to "end your turn", an answer could be lost. The hook gives it when the turn ends.
    waits = args.command == "wait" and args.task
    if not waits and (mail := store.mail(agent.conversation)):
        print(f"\n{mail}")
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
