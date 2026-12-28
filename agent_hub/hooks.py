"""What runs inside an agent's own hooks: it tracks turns and brings the user's messages."""

from __future__ import annotations

import json
import os
import select
import sys
import time
from pathlib import Path

from agent_hub import config, term
from agent_hub.store import Agent, Store

POLL = 0.5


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


def wait_for_user(store: Store, conversation: str, fd: int) -> str | None:
    parent, waiter = os.getppid(), os.getpid()
    if not store.listen(conversation, waiter):
        return None
    while os.getppid() == parent and not reader_gone(fd):
        text = store.claim(conversation, waiter)
        if text is None or text:
            return text
        time.sleep(POLL)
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
        if entry.get("type") != "assistant" or entry.get("isSidechain"):
            continue
        texts = [part["text"] for part in entry["message"]["content"] if part.get("type") == "text"]
        if texts:
            return (said or texts[-1].strip())[-1500:], str(entry["message"].get("model") or "")
    return said[-1500:], ""


def claude(store: Store) -> int:
    """Claude Code hook with asyncRewake: exit 2 starts a turn with what stands on stderr."""
    event = json.load(sys.stdin)
    agent = here("claude", str(event.get("session_id") or ""))
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT") != "cli" or not agent:
        return 0
    name = event.get("hook_event_name")
    store.register(agent)
    if name == "UserPromptSubmit":
        prompt = str(event.get("prompt") or "").lstrip()
        if not prompt.startswith(("<task-notification>", "[SYSTEM NOTIFICATION")):
            store.prompted(agent.conversation)
        return 0
    if name == "SessionStart" and event.get("source") == "compact":
        return 0
    text = None
    if name == "Stop":
        words, model = last_turn(event)
        store.used(agent.conversation, model)
        text = store.stopped(agent.conversation, words, term.asks(words))
    if not text:
        text = wait_for_user(store, agent.conversation, sys.stderr.fileno())
        if not text or entered(agent, text):
            return 0
    print(text, file=sys.stderr, flush=True)
    return 2


def entered(agent: Agent, text: str) -> bool:
    try:
        return term.enter(agent.session, agent.pane, text)
    except term.TerminalError:
        return False


def pi(store: Store, action: str, conversation: str, model: str) -> int:
    """Called by the Pi extension; prints one JSON object when the agent has to do something."""
    agent = here("pi", conversation, model)
    if not agent:
        return 0
    if action != "listen":
        store.register(agent)
    if action == "prompt":
        store.prompted(conversation)
    elif action == "stop":
        last = json.load(sys.stdin)
        store.used(conversation, str(last.get("model") or ""))
        words = str(last.get("text") or "").strip()[-1500:]
        nudge = store.stopped(conversation, words, term.asks(words))
        if nudge:
            print(json.dumps({"from": "hub", "text": nudge}))
    elif action == "listen":
        text = wait_for_user(store, conversation, sys.stdout.fileno())
        if text:
            print(json.dumps({"from": "user", "text": text}), flush=True)
    return 0


def on_status(store: Store) -> int:
    """agterm hook on every status change: a turn that ended with a question is blocked, not completed."""
    session = os.environ.get("AGT_SESSION_ID")
    if os.environ.get("AGT_EVENT_STATUS") != "completed" or not session:
        return 0
    try:
        if not store.asking_in(session) and not term.question_on(term.screen(session)):
            return 0
        # The user may have started another turn while this ran.
        if term.sessions().get(session, {}).get("status") != "active":
            term.mark_blocked(session)
    except term.TerminalError as error:
        print(error, file=sys.stderr)
    return 0
