"""What runs inside an agent's own hooks: it tracks turns and brings the user's messages."""

from __future__ import annotations

import json
import os
import select
import sys
import time
from pathlib import Path

from agent_hub import config, log, term, usage
from agent_hub.store import FROM_USER, Agent, HubError, Store

POLL = 0.5
# Seconds. A task from the page can come after its agent: the hub reads agterm first, which can be slow.
ARRIVES = 40
# How a prompt begins says who wrote it. The log keeps only this name, never the prompt.
SOURCES = (
    ("[agent-hub] Autopilot", "autopilot"),
    (FROM_USER, "hub"),
    ("<task-notification>", "background"),
    ("[SYSTEM NOTIFICATION", "notice"),
    ("<cross-session-message", "peer"),
    ("<agent-message", "peer"),
)
# Seconds. Claude Code writes a prompt and its origin into the transcript about 0.2 s after this hook starts.
WRITTEN = 3
RECENT = 5
TAIL = 1 << 20  # bytes


def here(kind: str, conversation: str, router: str = "") -> Agent | None:
    session, pane = os.environ.get("AGTERM_SESSION_ID"), os.environ.get("AGTERM_PANE_ID")
    if not (session and pane and conversation):
        return None
    # claude-router reads <provider>-router.json; the Pi extension passes its model, such as router/<profile>.
    router = router or os.environ.get("CLAUDE_ROUTER_PROVIDER", "")
    account, workspace = config.load().account(kind, os.environ), os.environ.get("AGTERM_WORKSPACE_ID", "")
    return Agent(kind, session, pane, conversation, account, router, workspace)


def reader_gone(fd: int) -> bool:
    """An in-place /restart keeps the agent's process but closes this hook's pipe."""
    poller = select.poll()
    poller.register(fd, select.POLLOUT)
    return any(event & (select.POLLERR | select.POLLHUP | select.POLLNVAL) for _, event in poller.poll(0))


def task_comes(store: Store, conversation: str, fd: int) -> bool:
    """If this agent can wait for messages now. A task that the agent opens itself has the hook of its own turn."""
    if store.current(conversation):
        return True
    parent, end = os.getppid(), time.time() + ARRIVES
    while time.time() < end and os.getppid() == parent and not reader_gone(fd):
        if store.current(conversation):
            return store.handed(conversation)
        time.sleep(POLL)
    return False


def wait_for_user(store: Store, conversation: str, fd: int) -> str | None:
    parent, waiter = os.getppid(), os.getpid()
    if not store.listen(conversation, waiter):
        return None
    while os.getppid() == parent and not reader_gone(fd):
        text = store.claim(conversation, waiter)
        if text is None or text:
            return text
        time.sleep(POLL)
    why = "parent_gone" if os.getppid() != parent else "reader_gone"
    if task := store.current(conversation):
        log.write("waiter.ended", why, task=task["id"])
    return None


def last_turn(event: dict) -> tuple[str, str]:
    """The agent's last words and the model that said them."""
    said = str(event.get("last_assistant_message") or "").strip()
    try:
        lines = Path(event["transcript_path"]).read_text(errors="replace").splitlines()[-200:]
    except (KeyError, TypeError, OSError):
        return said[-1500:], ""
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("type") != "assistant" or entry.get("isSidechain") or entry.get("isApiErrorMessage"):
            continue
        texts = [part["text"] for part in entry["message"]["content"] if part.get("type") == "text"]
        if texts:
            return (said or texts[-1].strip())[-1500:], str(entry["message"].get("model") or "")
    return said[-1500:], ""


def origin(event: dict, prompt: str) -> str:
    """Who wrote a prompt that looks typed: the input of the hook is the same for a scheduled or a plugin prompt."""
    start = time.time()
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(start - RECENT))
    while time.time() < start + WRITTEN:
        try:
            with open(event["transcript_path"], "rb") as file:
                file.seek(max(0, file.seek(0, os.SEEK_END) - TAIL))
                lines = file.read().decode(errors="replace").splitlines()
        except (KeyError, TypeError, OSError):
            lines = []
        for line in reversed(lines):
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("type") != "user" or not entry.get("promptSource") or entry["timestamp"] < since:
                continue
            content = entry["message"]["content"]
            if not isinstance(content, str):
                content = "\n".join(part.get("text", "") for part in content)
            if prompt in content:  # Claude Code puts its own words around the prompt of a plugin
                kind = (entry.get("origin") or {}).get("kind")
                return ("scheduled" if entry.get("isMeta") else "user") if kind in (None, "human") else kind
        time.sleep(0.1)
    return "user"


def claude(store: Store) -> int:
    """Claude Code hook with asyncRewake: exit 2 starts a turn with what stands on stderr."""
    event = json.load(sys.stdin)
    agent = here("claude", str(event.get("session_id") or ""))
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT") != "cli" or not agent:
        return 0
    name = event.get("hook_event_name")
    store.register(agent)
    transcript = str(event.get("transcript_path") or "")
    if transcript:
        store.reading(transcript, agent.conversation)  # the hub looks there if the agent still writes
    if name == "UserPromptSubmit":
        prompt = str(event.get("prompt") or "").lstrip()
        source = next((name for start, name in SOURCES if prompt.startswith(start)), "user")
        task = store.current(agent.conversation)
        if source == "user" and task and task["question"]:
            source = origin(event, prompt.rstrip())
        if not task:  # did the user act in a session that the page showed as blocked?
            log.write("prompt.submitted", source, session=agent.session)
        if source not in ("notice", "background"):
            store.prompted(agent.conversation, source, task["question"] if task else None)
        elif task:
            log.write("turn.started", source, task=task["id"])
        return 0
    if name == "SessionStart":
        if event.get("source") == "compact":
            return 0
        if not task_comes(store, agent.conversation, sys.stderr.fileno()):
            return 0
    text = None
    if name == "Stop":
        words, model = last_turn(event)
        store.used(agent.conversation, model)
        text = store.stopped(agent.conversation, words, term.asks(words))
    if name == "StopFailure":
        words = str(event.get("last_assistant_message") or event.get("error") or "").strip()[-1500:]
        store.broke(agent.conversation, usage.fault(words, str(event.get("error") or "")), words)
    if transcript and name in ("Stop", "StopFailure") and store.current(agent.conversation):
        usage.read(store, agent.conversation, transcript)
    if not text:
        text = wait_for_user(store, agent.conversation, sys.stderr.fileno())
        if not text or (store.from_user and entered(agent, text, store)):
            return 0
    print(text, file=sys.stderr, flush=True)
    return 2


def entered(agent: Agent, text: str, store: Store) -> bool:
    try:
        why = term.enter(agent.session, agent.pane, text)
    except term.TerminalError:
        why = "agterm"
    if not why:
        log.write("answer.typed", "", **store.claimed)
        return True
    task = store.claimed["task"]
    screen = term.keep(agent.session, agent.pane, task) if shareable(store, task, agent) else ""
    log.write("answer.notice", why, screen=screen, **store.claimed)
    return False


def shareable(store: Store, task: int, agent: Agent) -> bool:
    """An agent reads the report of a fault, so the screen of a private task is not kept."""
    try:
        return not config.load().secret(store.task(task)["space"], agent.account)
    except HubError:
        return False


def pi(store: Store, action: str, conversation: str, model: str) -> int:
    """Called by the Pi extension; prints one JSON object when the agent has to do something."""
    agent = here("pi", conversation, model)
    if not agent:
        return 0
    if action != "listen":
        store.register(agent)
    if action == "start":
        if file := json.loads(sys.stdin.read() or "{}").get("file"):  # a Pi before /reload sends nothing
            store.reading(str(file), conversation)
    elif action == "prompt":
        store.prompted(conversation)
    elif action == "stop":
        last = json.load(sys.stdin)
        store.used(conversation, str(last.get("model") or ""))
        words = str(last.get("text") or "").strip()[-1500:]
        if file := last.get("file"):
            store.reading(str(file), conversation)
        usage.told(store, conversation, last.get("turns") or [])
        if error := str(last.get("error") or "").strip():
            store.broke(conversation, usage.fault(error), usage.plain(error)[:1500])
            return 0
        nudge = store.stopped(conversation, words, term.asks(words))
        if nudge:
            print(json.dumps({"from": "hub", "text": nudge}))
    elif action == "listen":
        fd = sys.stdout.fileno()
        text = wait_for_user(store, conversation, fd) if task_comes(store, conversation, fd) else None
        if text and store.from_user:
            print(json.dumps({"from": "user", "text": text, **store.claimed}), flush=True)
        elif text:
            print(json.dumps({"from": "hub", "text": text}), flush=True)
    return 0


def on_status(store: Store) -> int:
    """agterm hook on every status change: a turn that ended with a question is blocked, not completed."""
    session = os.environ.get("AGT_SESSION_ID")
    if os.environ.get("AGT_EVENT_STATUS") != "completed" or not session:
        return 0
    try:
        why = "task" if store.asking_in(session) else ""
        if not why and not term.question_on(term.screen(session)):
            return 0
        # The user may have started another turn while this ran.
        if term.sessions().get(session, {}).get("status") != "active":
            term.mark_blocked(session)
            log.write("session.blocked", why or "screen", session=session)
    except term.TerminalError as error:
        log.failed("agterm.error", error, call="on-status")
        print(error, file=sys.stderr)
    return 0
