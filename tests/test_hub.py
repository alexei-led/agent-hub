import http.client
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext, suppress
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import urlencode

import pytest

from agent_hub import (
    __version__,
    brief,
    cli,
    config,
    doctor,
    files,
    hooks,
    log,
    phone,
    router,
    term,
    trace,
    usage,
    voice,
)
from agent_hub.config import Config
from agent_hub.install import COMMAND, install
from agent_hub.microphone import microphone
from agent_hub.server import SENDS, Hub, View, addressed, draft_place, judge, post_out, server, session_name
from agent_hub.store import Agent, HubError, Store, database

HUB = Path(__file__).resolve().parents[1] / "bin/agent-hub"
LEAD = Agent("claude", "S1", "P1", "conv-1")
WORKER = Agent("claude", "S5", "P5", "conv-5", "work")


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_HUB_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AGENT_HUB_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setattr(log, "repeats", {})
    store = Store()
    store.register(LEAD)
    yield store
    store.close()


@pytest.fixture
def task(store):
    return store.start(LEAD, "Fix sign-in", "/work/app", [])


def ask(store, task, text="Merge it?"):
    store.need(LEAD, [brief.decision(text, "CI is green.", ["Yes (Recommended)", "No"])])
    return store.task(task)["question"]


def test_a_message_reaches_the_agent_that_has_the_task_once(store, task):
    question = ask(store, task)
    store.listen("conv-1", 10)
    store.listen("conv-1", 11)
    store.answer(task, question, "Yes")
    assert store.claim("conv-1", 10) is None  # only the newest waiter

    read, write = os.pipe()
    os.close(read)
    assert hooks.wait_for_user(store, "conv-1", write) is None  # nobody reads: the answer stays
    os.close(write)

    store.listen("conv-1", 12)
    text = store.claim("conv-1", 12)
    assert "Merge it?" in text and "Answer: Yes" in text
    store.listen("conv-1", 13)
    assert store.claim("conv-1", 13) == ""
    store.prompted("conv-1")
    store.answer(task, None, "Use the new API")
    assert store.claim("conv-1", 13) is None  # a busy agent takes nothing
    assert store.stopped("conv-1", "") is None  # the message goes before the silent-stop check

    store.resume(Agent("pi", "S2", "P2", "conv-2"), task)
    store.answer(task, None, "one more thing")
    store.listen("conv-2", 20)
    assert store.claim("conv-1", 13) is None
    assert "one more thing" in store.claim("conv-2", 20)


def hook_env(monkeypatch):
    for name, value in (
        ("CLAUDE_CODE_ENTRYPOINT", "cli"),
        ("CLAUDE_CODE_SESSION_ID", "conv-1"),
        ("AGTERM_SESSION_ID", "S1"),
        ("AGTERM_PANE_ID", "P1"),
    ):
        monkeypatch.setenv(name, value)


@pytest.mark.parametrize(
    "then, written, accepted",
    [
        ("asks again", None, False),
        ("yes, merge", {"origin": {"kind": "human"}}, False),
        ("yes, merge", None, False),
        ("<task-notification> CI is green", None, True),
        ("PR watch tick", {"isMeta": True}, True),
        ("Worker 1 is done", {"origin": {"kind": "plugin", "name": "pi-crew"}}, True),
    ],
    ids=["new-question", "typed", "typed-unknown", "notification", "scheduled", "plugin"],
)
def test_an_answer_counts_only_for_the_open_question_the_user_saw(
    store, task, monkeypatch, tmp_path, then, written, accepted
):
    monkeypatch.setattr(hooks, "WRITTEN", 0.3)
    transcript = tmp_path / "conv-1.jsonl"
    # An old prompt with the same text says nothing about this one.
    old = {"type": "user", "promptSource": "system", "isMeta": True, "message": {"content": then}}
    entries = [{**old, "timestamp": "2026-12-01T10:00:00.000Z"}]
    if written:
        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        said = {"content": f"Claude Code says:\n{then}\n\nMore."}
        entries.append({"type": "user", "promptSource": "x", "timestamp": now, "message": said, **written})
    transcript.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
    seen = ask(store, task)
    if then == "asks again":
        ask(store, task, "Delete the branch?")
    else:
        hook_env(monkeypatch)
        event = {"session_id": "conv-1", "hook_event_name": "UserPromptSubmit", "prompt": then}
        event["transcript_path"] = str(transcript)
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
        assert hooks.claude(store) == 0
    if accepted:
        store.answer(task, seen, "Yes")
    else:
        with pytest.raises(HubError, match="question changed"):
            store.answer(task, seen, "Yes")
    assert bool([m for m in store.messages(task) if m["author"] == "user"]) is accepted


def test_an_older_message_does_not_close_a_newer_question(store, task):
    store.answer(task, None, "Also the CSV")
    question = ask(store, task)
    store.prompted("conv-1", "hub")
    assert store.task(task)["question"] == question
    store.prompted("conv-1")
    assert not store.task(task)["question"]


def test_a_task_shows_no_titles_that_its_readers_must_not_read(store, accounts):
    secret = store.start(WORKER, "Invoice export retry", "/work/app", [], "work")
    other = replace(WORKER, conversation="conv-6", pane="P6")
    mine = store.start(other, "Invoice export retry again", "/me/app", [], "personal")
    for space, shown in (("personal", False), ("work", True)):
        said = store.recall(mine, lambda row, space=space: config.load().recalls(row, WORKER, space))
        assert (f"- {secret} " in said) is shown


def test_an_answer_can_be_taken_back_until_the_agent_has_it(store, task):
    question = ask(store, task)
    store.answer(task, question, "Yes", hold=60)
    store.listen("conv-1", 10)
    assert store.claim("conv-1", 10) == ""
    store.autopilot(task, True)
    store.db.execute("update task set autopilot=1")  # its 10 seconds are over
    store.undo(task)
    assert store.pick(store.task(task))[1] > time.time() + 9  # and start again
    store.autopilot(task, False)
    assert store.task(task)["question"] == question
    store.answer(task, question, "No")
    assert "Answer: No" in store.claim("conv-1", 10)
    with pytest.raises(HubError, match="too late"):
        store.undo(task)


@pytest.mark.parametrize(
    "options, on, only_user, seconds, taken",
    [
        (["No", "Yes (Recommended) :: Squash"], True, "", 0, "Yes"),
        (["No", "Yes (Recommended)"], True, "", 60, None),
        (["No", "Yes (Recommended)"], False, "", 0, None),
        (["No", "Yes (Recommended)"], True, "release", 0, None),
        (["No", "Yes"], True, "", 0, None),
    ],
    ids=["takes", "time-left", "off", "only-user", "no-recommendation"],
)
def test_autopilot_takes_only_what_the_user_let_it(
    store, task, monkeypatch, options, on, only_user, seconds, taken
):
    monkeypatch.setattr("agent_hub.store.AUTOPILOT", seconds)
    store.autopilot(task, on)
    store.need(LEAD, [brief.decision("Merge it?", "CI is green.", options)], only_user)
    store.steer()
    assert [m["text"] for m in store.messages(task) if m["kind"] == "autopilot"] == ([taken] if taken else [])
    assert store.task(task)["state"] == ("working" if taken else "asking")


def test_a_brief_becomes_decisions_that_are_answered_together(store, task):
    decisions = brief.parse("""One change, two questions.

## Which fix?
A retry sends one invoice twice.
- it happens on Mondays
- [ ] Add a key (Recommended) :: Safe to repeat.
- [ ] Turn retries off
---
## Old rows too?
40 rows are wrong.
- [ ] Yes (Recommended)
""")
    assert [d["question"] for d in decisions] == ["Which fix?", "Old rows too?"]
    assert "One change" in decisions[0]["context"] and "on Mondays" in decisions[0]["context"]
    assert decisions[0]["options"][0] == {"text": "Add a key", "why": "Safe to repeat.", "pick": True}
    assert (
        brief.compose(decisions, ["Add a key", "No"])
        == "1. Which fix?\n   Add a key\n2. Old rows too?\n   No"
    )
    with pytest.raises(HubError, match="no context"):
        store.need(LEAD, [brief.decision("Merge it?", "", ["Yes"])])


@pytest.mark.parametrize(
    "text, found",
    [
        ("invoices duplicate", True),
        ("ДУБЛИКАТОВ счёта", True),
        ("idempotent keys", True),
        ("billing 12", True),
        ("#1", True),
        ("invoice banana", False),
        ('"(*', False),
    ],
    ids=[
        "any-order",
        "russian-forms",
        "why-of-an-answer",
        "repository-and-issue",
        "number",
        "one-word-missing",
        "syntax",
    ],
)
def test_find_reads_everything_that_was_said(store, text, found):
    store.start(
        LEAD, "Duplicate invoice", "/w/billing", ["https://github.com/o/r/issues/12"], goal="Дубликаты счетов"
    )
    store.need(
        LEAD, [brief.decision("Which fix?", "A retry repeats it.", ["Key :: Needs an idempotency column"])]
    )
    assert [row["title"] for row in store.find(text)] == (["Duplicate invoice"] if found else [])


@pytest.mark.parametrize(
    "text, project, found",
    [
        ("Invoice was sent twice again", "", [1, 2]),
        ("Invoice sent twice", "/w/shop", [2, 1]),
        ("A new invoice", "", []),
        ("", "", []),
    ],
    ids=["open-and-ended", "same-repository-first", "one-word", "empty"],
)
def test_a_draft_finds_similar_tasks(hub, store, text, project, found):
    store.start(LEAD, "Invoice sent twice", "/w/billing", [], goal="A retry repeats it")
    store.finish(LEAD, "Merged", True)
    store.start(LEAD, "Invoice sent twice by the shop", "/w/shop", [])
    rows = json.loads(hub("GET", f"/api/similar?{urlencode({'text': text, 'project': project})}")[1])
    assert [row["id"] for row in rows] == found
    assert all({"title", "state", "since", "repos"} <= set(row) for row in rows)


def test_a_subject_that_comes_back_often_still_finds_its_tasks(store):
    for _ in range(4):  # one more than a rare word can have
        store.finish(LEAD, "Merged", True) if store.current("conv-1") else None
        store.start(LEAD, "Invoice sent twice", "/w", [])
    assert len(store.similar("Invoice sent twice", "/w")) == 4


@pytest.mark.parametrize(
    "text, name",
    [
        ("Team: please fix the sign-in retry, it fails on Mondays", "fix sign-in retry"),
        ("Почини вход: он падает", "shop task"),
        ("Проверь billing", "billing task"),
        ("agent-hub", "agent-hub task"),
        ("https://github.com/o/r/issues/1 and src/a.py", "shop task"),
        ("Synchronization authentication documentation", "Synchronization authentication"),
    ],
    ids=["english", "russian", "one-word", "name-of-the-hub", "links", "long"],
)
def test_a_new_session_has_a_short_name(text, name):
    assert session_name(text, "/w/shop") == name


@pytest.mark.parametrize(
    "name, good",
    [
        ("sign-in retry", True),
        ("agent-hub", False),
        ("one two three four five", False),
        ("вход retry", False),
        ("--target other", False),
        ("internationalization documentation", False),
    ],
    ids=["good", "name-of-the-hub", "five-words", "not-ascii", "option", "too-long"],
)
def test_the_agent_names_the_session_of_its_task(store, task, monkeypatch, capsys, name, good):
    hook_env(monkeypatch)
    calls = []
    monkeypatch.setattr(term, "ctl", lambda *args: calls.append(args) or "")
    monkeypatch.setattr(sys, "argv", ["agent-hub", "name", "--", name])
    assert cli.main() == (0 if good else 1)
    assert calls == ([("session", "rename", name, "--target", "S1")] if good else [])
    assert good or "2 to 4 English words" in capsys.readouterr().err


def test_a_silent_stop_is_asked_about_once_and_then_shown_to_the_user(store, task):
    assert "agent-hub need" in store.stopped("conv-1", "tests pass")
    assert store.stopped("conv-1", "tests pass") is None
    assert store.task(task)["state"] == "quiet"
    assert store.messages(task)[-1]["text"] == "tests pass"


@pytest.mark.parametrize(
    "words, moved",
    [
        ("CI is green.\n\n**May I merge PR 3?**", True),
        ("① ✅ Built → ② ❓ Merge\n\nWaiting for your word.", True),
        ("Why did it fail? The token expired.\n① ✅ Fixed → ② ⏳ CI → ③ ❓ Merge", False),
    ],
    ids=["question", "status-line", "no-question"],
)
def test_a_question_in_the_terminal_moves_to_the_page(store, task, words, moved):
    assert "agent-hub wait" in store.stopped("conv-1", words, term.asks(words))
    store.wait(LEAD, "CI")
    assert bool(store.stopped("conv-1", words, term.asks(words))) is moved
    assert store.stopped("conv-1", words, term.asks(words)) is None  # asked once, then the task just waits
    assert store.task(task)["state"] == "waiting"


# Claude Code with only its input: a backslash before Enter makes a new line.
TERMINAL = """#!{python}
import sys
from pathlib import Path
draft, sent = Path(__file__).with_name("draft"), Path(__file__).with_name("sent")
now = draft.read_text()
if "type" not in sys.argv:
    print("❯ hi\\n⏺ Done.\\n────\\n❯ " + (now or 'Try "fix it"') + "\\n────\\n  -- INSERT --")
    sys.exit()
keys = sys.stdin.read()
if keys == "\\n" and not now.endswith("\\\\"):
    sent.write_text(now)
draft.write_text(
    now[:-1] if keys == "\\x7f" else now + keys if keys != "\\n" else now[:-1] + keys if now.endswith("\\\\") else ""
)
"""


def logged(tmp_path):
    return "".join(path.read_text() for path in (tmp_path / "home/log").glob("*.jsonl"))


@pytest.mark.parametrize(
    "draft, kind, as_user, private",
    [
        ("", "answer", True, False),
        ("wait, ", "answer", False, False),
        ("", "autopilot", True, False),
        ("wait, ", "answer", False, True),
    ],
    ids=["free-input", "draft", "autopilot", "draft-private"],
)
def test_the_claude_hook_wakes_the_agent_with_the_answer(
    store, task, monkeypatch, tmp_path, draft, kind, as_user, private
):
    (tmp_path / "config.json").write_text(json.dumps({"accounts": {"personal": {"private": private}}}))
    question = ask(store, task, "Merge it\nto main?")
    hook_env(monkeypatch)
    (tmp_path / "agtermctl").write_text(TERMINAL.format(python=sys.executable))
    (tmp_path / "agtermctl").chmod(0o755)
    (tmp_path / "draft").write_text(draft)
    monkeypatch.setenv("AGTERMCTL", str(tmp_path / "agtermctl"))
    child = subprocess.Popen(
        [sys.executable, HUB, "claude-hook"], text=True, stdin=subprocess.PIPE, stderr=subprocess.PIPE
    )
    child.stdin.write(json.dumps({"session_id": "conv-1", "hook_event_name": "Stop"}))
    child.stdin.close()
    deadline = time.time() + 10
    while store.task(task)["waiter"] is None and time.time() < deadline:
        time.sleep(0.01)
    store.answer(task, question, "Yes\x1b @README", kind)
    assert child.wait(10) == (0 if as_user else 2)
    said = (tmp_path / "sent").read_text() if as_user else child.stderr.read().replace("\x1b", " ")
    assert ("Autopilot" in said) is (kind == "autopilot")
    assert [line.strip() for line in said.splitlines()[1:]] == [
        "Question: Merge it",
        "to main?",
        "Answer: Yes  @README",
    ]
    assert (tmp_path / "draft").read_text() == draft
    # The trace names the step; the screen is kept only when typing failed, and never for private work.
    report = trace.report(task)
    assert ("✓ typed" if as_user else "✗ typed     ") in report
    screens = list((tmp_path / "home/screens").glob("*"))
    assert bool(screens) is (not as_user and not private) and ("Screen: " in report) is bool(screens)
    for text in ("Merge it", "README", "Fix sign-in", "/work/app", "wait,"):
        assert text not in report + logged(tmp_path)


STATUS_LINE = """
⏺ Both parts are merged.

  May I delete the three working copies?

  ① ✅ Merged → ② ✅ Tasks closed →
  ③ {mark} Clean up

✻ Brewed for 58s · done 10:27 AM
────────────────
❯ {typed}
────────────────
  -- INSERT --
"""


@pytest.mark.parametrize(
    "screen, waits",
    [
        (STATUS_LINE.format(mark="❓", typed=""), True),
        (STATUS_LINE.format(mark="⏳", typed=""), False),
        (STATUS_LINE.format(mark="❓", typed="") + "❯ yes\n⏺ Deleting them.\n", False),
        (STATUS_LINE.format(mark="❓", typed="") + "❯ /reload-plugins\n  ⎿  Reloaded\n", True),
        (STATUS_LINE.format(mark="⏳ Review → ④ ❓", typed=""), False),
        ("⏺ Done.\n\n  Do you want a PR?\n\n✻ Crunched for 3m 13s · done 10:30 AM\n───\n❯ \n", True),
        ("⏺ Why did it fail? The token expired.\n\n✻ Crunched for 3s\n───\n❯ \n", False),
        ("⏺ Done.\n\n  Do you want a PR?\n\n✻ Crunched for 3s\n───\n❯ yes\n⏺ Opening it.\n", False),
    ],
    ids=[
        "pending-decision",
        "pending-work",
        "answered-since",
        "command-since",
        "decision-later",
        "claude-question",
        "question-answered-inline",
        "claude-question-answered-since",
    ],
)
def test_a_question_left_on_the_screen_is_found(screen, waits):
    found = term.question_on(screen)
    assert bool(found) is waits
    if waits:
        assert "?" in found


PERMISSION = """
❯ Make an empty file

⏺ Bash(touch a.txt)
  ⎿  Waiting…

────────────────
 Bash command

 touch a.txt
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 Do you want to proceed?
 ❯ 1. Yes
   2. No
"""


def test_a_dialog_that_covers_the_input_is_found():
    assert term.dialog(PERMISSION) == "Bash command\ntouch a.txt\nDo you want to proceed?"
    assert term.dialog(STATUS_LINE.format(mark="❓", typed="")) == ""


@pytest.fixture
def accounts(tmp_path, store):
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "accounts": {
                    "personal": {"owners": ["me"]},
                    "work": {
                        "owners": ["acme(?:-labs)?"],
                        "claude": "/h/.claude-work",
                        "pi": "/h/pi/work",
                        "private": True,
                        "folders": [str(tmp_path / "local")],
                    },
                },
                "projects": [str(tmp_path / "code")],
                "launch": {
                    "claude personal": "claude",
                    "claude work": "claude-work",
                    "claude work gpt": "claude-gpt",
                    "pi work": "pi-work",
                    "pi work *": "pi-work --model *",
                },
            }
        )
    )
    return config.load()


@pytest.mark.parametrize(
    "kind, env, router, command",
    [
        ("claude", {}, "", "claude"),
        ("claude", {"CLAUDE_CONFIG_DIR": "/h/.claude-work"}, "gpt", "claude-gpt"),
        ("claude", {"CLAUDE_CONFIG_DIR": "/h/.claude-work"}, "new-profile", "claude-work"),
        (
            "pi",
            {"PI_CODING_AGENT_SESSION_DIR": "/h/pi/work/--app--"},
            "router/mixed",
            "pi-work --model router/mixed",
        ),
        ("pi", {"PI_CODING_AGENT_SESSION_DIR": "/h/pi/work"}, "x; rm -rf ~", "pi-work"),
        ("pi", {"PI_CODING_AGENT_SESSION_DIR": "/h/pi/worker"}, "router/mixed", None),
    ],
    ids=["default", "work-profile", "unknown-profile", "pi-model", "shell-injection", "sibling-folder"],
)
def test_an_agent_continues_on_its_account_and_router_profile(accounts, kind, env, router, command):
    assert accounts.launcher(kind, accounts.account(kind, env), router) == command


@pytest.mark.parametrize(
    "launch, model, router, command",
    [
        ("claude work", "", "", "claude-work"),
        ("claude work", "opus", "", "claude-work --model opus"),
        ("claude work gpt", "gpt-6", "gpt", "claude-gpt --model gpt-6"),
        ("pi work", "nova", "nova", "pi-work --model nova"),
        ("pi work kimi", "nova", "nova", "pi-work --model nova"),
        ("claude work none", "", None, None),
        ("claude work", "x; rm -rf ~", None, None),
        ("claude work", "--resume", None, None),
    ],
)
def test_the_user_types_an_agent_or_a_model(accounts, launch, model, router, command):
    if command is None:
        with pytest.raises(HubError):
            accounts.setup(launch, model)
    else:
        (_, _, found), line = accounts.setup(launch, model)
        assert (found, line) == (router, command)


def test_no_screen_is_kept_when_the_account_is_private_or_unknown(accounts):
    assert accounts.secret("work") and accounts.secret("personal", "work") and accounts.secret("", "")
    assert not accounts.secret("personal", "") and not Config().secret("", "")


def test_the_repository_or_folder_decides_whose_work_it_is(accounts, tmp_path):
    repository = str(tmp_path / "w")
    subprocess.run(["git", "init", "-q", repository], check=True)
    subprocess.run(
        ["git", "-C", repository, "remote", "add", "origin", "git@github.com:Acme-Labs/app.git"], check=True
    )
    assert accounts.owner(repository, []) == "work"
    assert accounts.owner(str(tmp_path / "local/docs"), []) == "work"
    assert accounts.owner(str(tmp_path), ["app-5yj", "https://github.com/me/app/issues/3"]) == "personal"
    assert accounts.owner(str(tmp_path), ["https://github.com/someone/app/issues/3"]) == ""


def command(monkeypatch, capsys):
    """Runs one agent-hub command as the agent of a conversation, and returns what it prints."""

    def run(conversation, pane, *args):
        hook_env(monkeypatch)
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", conversation)
        monkeypatch.setenv("AGTERM_PANE_ID", pane)
        monkeypatch.setattr(sys, "argv", ["agent-hub", *args])
        cli.main()
        return "".join(capsys.readouterr())

    return run


def test_an_agent_hears_of_each_running_task_one_time(store, accounts, agterm, monkeypatch, capsys):
    run = command(monkeypatch, capsys)
    for session in ("S5", "S6"):
        agterm[session] = node(session, "active")
    store.register(WORKER)
    store.start(WORKER, "Client work", "/c", [], "work")
    store.start(Agent("claude", "S7", "P7", "conv-7"), "Closed session", "/d", [])
    store.register(Agent("claude", "S8", "P8", "conv-8"))
    store.start(Agent("claude", "S8", "P8", "conv-8"), "Before clear", "/e", [])
    store.register(Agent("claude", "S8", "P8", "conv-after-clear"))
    mine = store.start(LEAD, "Sign-in", "/work/app", [])
    assert "Other tasks run" not in run("conv-1", "P1", "stage", "planning", "alone")
    store.start(Agent("claude", "S6", "P6", "conv-6"), "Load\ntest", "/work/other", [])
    with monkeypatch.context() as broken:
        broken.setattr(term, "sessions", Mock(side_effect=term.TerminalError("no socket")))
        assert "Other tasks run" not in run("conv-1", "P1", "stage", "implementing", "work")
    said = run("conv-1", "P1", "stage", "implementing", "work")
    assert "Load test (/work/other)" in said and "not the user" in said
    assert "Client work" not in said and "Closed session" not in said and "Before clear" not in said
    assert "Load test" not in run("conv-1", "P1", "stage", "implementing", "more work")
    assert "Sign-in (/work/app)" in run("conv-6", "P6", "plan", "1", "measure")
    assert "Load test" in run("conv-9", "P1", "resume", str(mine))  # a new agent knows nothing
    store.continued(mine, "S9", "claude")  # the user continues it from the page
    store.register(Agent("claude", "S9", "P9", "conv-10"))
    assert "Load test" in run("conv-10", "P9", "resume", str(mine))


def test_only_its_own_account_reads_a_private_task(accounts, store, monkeypatch, capsys):
    store.register(WORKER)
    task = str(store.start(WORKER, "Fix billing", "/w", [], "work"))

    run = command(monkeypatch, capsys)
    assert "Fix billing" in run("conv-5", "P5", "history", task)
    for args in (
        ["peers"],
        ["history", task],
        ["history", "--find", "billing"],
        ["resume", task],
        ["start", "Fix billing again", "--goal", "Billing needs a fix"],
    ):
        assert "Fix billing" not in run("conv-1", "P1", *args)
    assert store.task(int(task))["conversation"] == "conv-5"


def node(session, status):
    return {"id": session, "workspace_id": "W1", "name": "app", "workspace": "w", "status": status}


@pytest.fixture
def agterm(monkeypatch):
    """The sessions that agterm has."""
    sessions = {"S1": node("S1", "blocked"), "S9": node("S9", "blocked"), "S8": node("S8", "active")}
    monkeypatch.setattr(term, "sessions", lambda: dict(sessions))
    monkeypatch.setattr(term, "screen", lambda session: STATUS_LINE.format(mark="❓", typed=""))
    monkeypatch.setattr(phone, "paired", lambda: False)
    return sessions


@pytest.fixture
def running(store, agterm):
    running = server(store, 0)
    threading.Thread(target=running.serve_forever, args=(0.01,), daemon=True).start()
    yield running
    running.shutdown()
    running.server_close()


def place(hub, do, body):
    """Send one text without the seconds for Undo. Returns what the page gets."""
    body = dict(body)
    shared = {"files": [], **{name: body.pop(name) for name in ("draft", "files", "seen") if name in body}}
    code, reply = hub("POST", "/api/send", {**shared, "parts": [{"do": do, **body}]})
    if code != 200:
        return code, reply
    with closing(Store()) as store:
        store.hurry(json.loads(reply)["id"])
        assert post_out(store, lambda: None)
        [part] = json.loads(store.outbox()[-1]["body"])["parts"]
    return (
        (409, json.dumps({"error": part["fault"]}))
        if part["fault"]
        else (200, json.dumps({"task": part["task"]}))
    )


@pytest.fixture
def hub(running):

    def call(method, path, body=None, **headers):
        link = http.client.HTTPConnection("127.0.0.1", running.server_port, timeout=5)
        base = {"Content-Type": "application/json"} if body is not None else {}
        link.request(
            method,
            path,
            body if isinstance(body, bytes) else json.dumps(body) if body is not None else None,
            {**base, **{k.replace("_", "-"): v for k, v in headers.items()}},
        )
        reply = link.getresponse()
        return reply.status, reply.read()

    return call


@pytest.mark.parametrize(
    "headers, status",
    [
        ({}, 200),
        ({"Accept": "image/avif"}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"Origin": "https://evil.example"}, 403),
        ({"Host": "evil.example"}, 403),
        ({"Host": "127.0.0.1:50000", "Origin": "http://127.0.0.1:50000"}, 200),
    ],
    ids=["page", "image", "other-site", "origin", "host", "forwarded"],
)
def test_only_the_page_gets_a_stream_and_only_a_few(running, headers, status):
    links, replies = [], []

    def stream():
        links.append(http.client.HTTPConnection("127.0.0.1", running.server_port, timeout=5))
        links[-1].request("GET", "/api/events", headers={"Accept": "text/event-stream", **headers})
        replies.append(links[-1].getresponse())  # a reply that is dropped closes its stream
        if replies[-1].status != 200:
            replies[-1].read()
        return replies[-1].status

    assert stream() == status
    if status == 200:
        assert [stream() for _ in range(8)][-2:] == [200, 503]
        for reply in replies:
            reply.close()


def test_the_page_hears_of_a_write_from_another_process(running, store, task):
    view = running.view
    view.current()  # reads the screens
    view.pool = ThreadPoolExecutor(1)  # as after start(): built only after a change
    link = http.client.HTTPConnection("127.0.0.1", running.server_port, timeout=5)
    link.request("GET", "/api/events", headers={"Accept": "text/event-stream"})
    reply = link.getresponse()

    def told():
        while not (line := reply.readline()).startswith(b"data: "):
            pass
        return line.decode()[6:].strip()

    first = told()
    assert view.current()[0] == first
    ask(Store(), task)  # as agent-hub need does
    tag, _, state = view.current()
    assert state["now"][0]["needs"] == "question" and told() == tag != first
    link.close()


def test_a_slow_screen_holds_nothing_back_and_an_old_one_is_not_shown(store, agterm, monkeypatch):
    free, screen = threading.Event(), STATUS_LINE.format(mark="❓", typed="")
    monkeypatch.setattr(term, "screen", lambda _: free.wait(5) and screen)
    view = View(store)
    view.pool = ThreadPoolExecutor(1)

    def shown():
        return next(s["text"] for s in view.current()[2]["sessions"] if s["session"] == "S9")

    def until(text):
        free.set()
        for _ in range(100):
            if text in shown():
                return True
            time.sleep(0.01)
        return False

    assert shown() == ""
    assert until("delete the three")
    free.clear()
    agterm["S9"] = {**agterm["S9"], "statusSince": 2}  # another turn: what it asked before is gone
    view.read_tree()
    assert shown() == ""
    assert until("delete the three")


def test_the_state_has_the_messages_of_the_list_and_a_task_has_all(hub, store, task):
    store.answer(task, None, "Do it")  # after it, an older answer of autopilot is not the last word
    for note in ("one", "two", "three"):
        store.stage(LEAD, "implementing", note, [])
    listed = json.loads(hub("GET", "/api/state")[1])["now"][0]
    assert [m["text"] for m in listed["messages"]] == ["Do it", "implementing: three"]
    assert len(json.loads(hub("GET", f"/api/tasks?task={task}")[1])[0]["messages"]) == 4


def test_the_page_shows_tasks_and_untracked_sessions_that_wait(hub, task, tmp_path):
    state = json.loads(hub("GET", "/api/state")[1])
    assert [t["title"] for t in state["now"]] == ["Fix sign-in"]
    assert [(s["session"], "delete the three" in s["text"]) for s in state["sessions"]] == [("S9", True)]

    (tmp_path / "config.json").write_text("{")
    state = json.loads(hub("GET", "/api/state")[1])
    assert "config.json" in state["trouble"] and state["now"]


def runs(agent, status="", **more):
    pane = {"kind": "left", "paneID": "P7"}
    return {**node("S7", status), "foreground": ["/bin/" + agent], "surfaces": [pane], **more}


@pytest.mark.parametrize(
    "session, known, free, status",
    [
        (runs("claude"), False, True, 200),
        (runs("claude"), False, False, 409),
        (runs("claude", "active"), False, True, 409),
        (runs("pi"), True, True, 200),
        (runs("pi"), False, True, 409),
        (runs("zsh"), False, True, 409),
    ],
    ids=["claude", "draft", "works", "pi", "pi-before-reload", "no-agent"],
)
def test_the_user_can_track_a_session_that_already_runs(
    hub, store, agterm, monkeypatch, session, known, free, status
):
    agterm["S7"] = session
    monkeypatch.setattr(term, "screen", lambda _: "")
    typed = []
    monkeypatch.setattr(term, "enter", lambda *args, **_: typed.append(args) or ("" if free else "draft"))
    if known:
        store.register(Agent("pi", "S7", "P7", "conv-7"))
    listed = [s for s in json.loads(hub("GET", "/api/state")[1])["sessions"] if s["session"] == "S7"]
    assert [s["needs"] for s in listed] == ([] if session["foreground"] == ["/bin/zsh"] else [""])
    assert hub("POST", "/api/track", {"session": "S7"})[0] == status
    assert [args[:2] for args in typed] == ([("S7", "P7")] if status == 200 or not free else [])


def test_the_user_can_answer_a_session_without_a_task(hub, agterm, monkeypatch):
    agterm["S7"] = runs("claude")
    typed = []
    monkeypatch.setattr(term, "enter", lambda *args, **_: typed.append(args) or "")
    seen = next(
        s["text"] for s in json.loads(hub("GET", "/api/state")[1])["sessions"] if s["session"] == "S7"
    )
    say = {"session": "S7", "text": "Yes, delete them"}
    assert hub("POST", "/api/say", {**say, "seen": "An older question?"})[0] == 409
    assert hub("POST", "/api/say", {**say, "seen": seen})[0] == 200
    assert typed == [("S7", "P7", "Yes, delete them")]


def test_a_task_that_asks_in_the_terminal_gets_its_answer_from_the_page(hub, store, task, monkeypatch):
    store.wait(LEAD, "a confirmation in the terminal")
    shown = json.loads(hub("GET", "/api/state")[1])["now"][0]
    assert (shown["needs"], shown["dialog"]) == ("terminal", False) and "delete the three" in shown["text"]
    answer = {"task": task, "question": None, "text": "Yes"}
    assert hub("POST", "/api/answer", {**answer, "seen": "An older question?"})[0] == 409
    assert hub("POST", "/api/answer", {**answer, "seen": shown["text"]})[0] == 200
    store.listen("conv-1", 10)
    assert "Yes" in store.claim("conv-1", 10)

    monkeypatch.setattr(term, "screen", lambda _: PERMISSION)
    other = View(store).state()["sessions"][0]
    assert other["dialog"] and "touch a.txt" in other["text"]


def test_results_wait_for_the_user_and_then_go_to_done(hub, store, agterm, monkeypatch):
    closed: list[str] = []
    monkeypatch.setattr(term, "ctl", lambda *args: closed.append(args[-1]) or "")
    for n in range(60):
        agent = Agent("claude", f"T{n}", f"Q{n}", f"c{n}")
        store.register(agent)
        store.start(agent, f"Task {n}", "/code/shop" if n % 2 else "/code/docs", [])
        store.finish(agent, "Merged", good=n % 10 > 0)

    def done(**query):
        text = "&".join(f"{key}={value}" for key, value in query.items())
        found = json.loads(hub("GET", f"/api/done?{text}")[1])
        return [task["title"] for task in found["tasks"]], found["total"], found["projects"]

    assert len(json.loads(hub("GET", "/api/state")[1])["now"]) == 60  # none is lost behind a limit
    assert done() == ([], 0, [])
    agterm["T5"] = node("T5", "completed")
    agterm["T6"] = {**node("T6", "active"), "parent": "T5"}
    assert hub("POST", "/api/close", {"task": 6})[0] == 409  # a companion works
    stays = {t["id"]: t["stays"] for t in View(store).state()["now"]}  # a new view reads the tree now
    assert "still works" in stays[6] and not stays[2]  # task 2 has no open session
    assert hub("POST", "/api/close", {"task": 7, "keep": True})[0] == 200 and not closed
    agterm["T6"]["status"] = "blocked"
    assert hub("POST", "/api/close", {"task": 6})[0] == 409  # or asks the user something
    agterm["T6"]["status"] = "completed"
    worker = Agent("claude", "T6", "Q6", "c6")
    own = store.start(worker, "The own task of the companion", "/code/shop", [])
    assert hub("POST", "/api/close", {"task": 6})[0] == 409  # or has its own open task
    store.dismiss(own)
    agterm["T1"] = node("T1", "completed")
    store.start(Agent("claude", "T1", "Q1", "c1"), "The next task in the same session", "/code/shop", [])
    for number in (6, 1, 2, 3):
        assert hub("POST", "/api/close", {"task": number})[0] == 200
    assert closed == ["T5"]
    titles, total, projects = done(limit=2)
    assert (len(titles), total, sorted(projects)) == (2, 6, ["/code/docs", "/code/shop"])
    days = json.loads(hub("GET", "/api/done?limit=1")[1])["days"]
    assert [(d["count"], d["failed"]) for d in days] == [(6, 2)]
    assert set(done(project="/code/docs")[0]) == {"Task 0", "Task 2", "Task 6"}
    assert done(failed=1)[0] == ["The own task of the companion", "Task 0"]
    assert hub("GET", "/api/done?limit=x")[0] == 400


@pytest.mark.parametrize(
    "report, state, note",
    [
        (lambda s: ask(s, 1), "asking", "read the code"),
        (lambda s: s.wait(LEAD, "CI of pull request 7"), "waiting", "CI of pull request 7"),
        (lambda s: s.stage(LEAD, "reviewing", "the diff", []), "working", "the diff"),
    ],
    ids=["question", "wait", "stage"],
)
def test_a_dropped_task_comes_back_as_it_was(store, task, report, state, note):
    store.stage(LEAD, "analyzing", "read the code", [])
    report(store)
    before = dict(store.task(task))
    store.dismiss(task)
    store.restore(task)
    after = store.task(task)
    assert (after["state"], after["note"], after["question"]) == (state, note, before["question"])
    with pytest.raises(HubError):
        store.restore(task)  # nothing is dropped now
    store.dismiss(task)
    with pytest.raises(HubError):
        store.dismiss(task, done=True)  # a second end would hide what restore must undo
    store.resume(LEAD, task)  # the agent goes on, and resume says nothing
    with pytest.raises(HubError):
        store.restore(task)
    assert store.task(task)["state"] == "working"


@pytest.mark.parametrize(
    "session, companion, status",
    [
        ("S7", "completed", 200),
        ("S7", "active", 409),
        ("S7", "blocked", 409),
        ("S1", "completed", 409),
        ("S8", "completed", 409),
    ],
    ids=["idle", "companion-works", "companion-asks", "has-a-task", "no-agent"],
)
def test_the_user_closes_only_an_idle_session_without_a_task(
    hub, task, agterm, monkeypatch, session, companion, status
):
    closed: list[str] = []
    monkeypatch.setattr(term, "ctl", lambda *args: closed.append(args[-1]) or "")
    monkeypatch.setattr(term, "screen", lambda _: "")
    agterm["S7"] = runs("claude", "completed")
    agterm["S9"] = {**node("S9", companion), "parent": "S7"}
    assert hub("POST", "/api/shut", {"session": session})[0] == status
    assert closed == ([session] if status == 200 else [])


@pytest.mark.parametrize(
    "steps, step, pull, opened, busy, looks",
    [
        (2, 3, "MERGED", True, False, True),
        (0, 0, "MERGED", True, False, True),
        (2, 3, "OPEN", True, False, False),
        (2, 2, "MERGED", True, False, False),
        (2, 3, "MERGED", True, True, False),
        (2, 3, "OPEN", False, True, True),
        (0, 0, "", False, False, False),
    ],
    ids=["merged", "no-plan", "open-pull", "open-step", "works", "closed-session", "closed-without-plan"],
)
def test_the_hub_says_that_a_task_looks_finished(store, task, agterm, steps, step, pull, opened, busy, looks):
    link = "https://github.com/me/app/pull/7"
    if pull:
        store.stage(LEAD, "finalizing", "", [link])
    if steps:
        store.plan(LEAD, step, ["fix", "merge"])
    store.wait(LEAD, "the deployment")
    if not busy:
        store.listen("conv-1", 10)
    agterm["S1"]["status"] = "completed"
    if not opened:
        del agterm["S1"]
    view = View(store)
    view.pulls = {link: (0, pull)}
    assert bool(view.state()["now"][0]["finished"]) is looks
    if looks:
        store.unfinished(task)
        assert not view.state()["now"][0]["finished"]
        store.wait(LEAD, "a review")
        assert view.state()["now"][0]["finished"]
        store.dismiss(task, done=True)
        assert view.state()["now"][0]["needs"] == "result"


def test_the_result_shows_what_is_left_in_git(tmp_path):
    main, side = tmp_path / "shop", tmp_path / "shop.worktrees/fix"

    def git(*args, folder=main):
        who = ("-c", "user.name=a", "-c", "user.email=a@b.c", "-c", "commit.gpgsign=false")
        subprocess.run(["git", "-C", folder, *who, *args], check=True, capture_output=True)

    main.mkdir()
    git("init", "-b", "main")
    git("commit", "--allow-empty", "-m", "first")
    git("worktree", "add", "-b", "fix", str(side))
    (side / "a").write_text("a")

    def left(merged=False):
        return config.left(str(main), str(side), "fix", merged)

    assert ("1 file not committed in shop.worktrees/fix", False) in left()
    git("add", ".", folder=side)
    git("commit", "-m", "second", folder=side)
    assert left() == [
        ("No uncommitted files in shop.worktrees/fix", True),
        ("1 commit of fix not pushed", False),
    ]
    assert left(merged=True)[1] == ("Branch fix is merged, but not removed", False)
    git("remote", "add", "origin", str(tmp_path / "nowhere"))
    assert config.left(str(main), str(main), "main", False)[1] == ("1 commit in shop not pushed", False)
    (main / ".git/index").write_text("broken")
    assert config.left(str(main), str(main), "main", False)[0] == ("git does not answer in shop", False)
    (main / ".git/index").unlink()
    git("worktree", "remove", str(side))
    git("branch", "-D", "fix")
    assert left() == [("Worktree shop.worktrees/fix is removed", True), ("Branch fix is removed", True)]


def test_the_user_gets_one_notification_when_a_task_starts_to_wait(store, task, agterm, monkeypatch):
    sent = []
    monkeypatch.setattr(term, "ctl", lambda *args, **_: sent.append(args[:3]))
    view = View(store)

    def look():
        view.tell([task for task in view.state()["now"] if task["needs"]])

    agterm["S1"]["status"] = "active"
    look()
    ask(store, task, "Merge it?")
    look()
    look()
    assert sent == [("notify", "Merge it?", "--title=Fix sign-in")]
    ask(store, task, "Delete the branch?")
    look()
    assert [args[1] for args in sent] == ["Merge it?", "Delete the branch?"]


def test_a_closed_task_continues_in_one_new_session(hub, store, agterm, accounts, monkeypatch, tmp_path):
    first = Agent("claude", "S7", "P7", "conv-7", "work", "gpt")
    task = store.start(first, "Fix billing", str(tmp_path / "gone"), [], "work", str(tmp_path))
    store.need(first, [brief.decision("Merge it?", "CI is green.", ["Yes"])])
    store.answer(task, store.task(task)["question"], "Yes")
    shown = next(t for t in json.loads(hub("GET", "/api/state")[1])["now"] if t["id"] == task)
    assert (shown["needs"], shown["launch"]) == ("closed", "claude-gpt")

    calls = []

    def ctl(*args):
        calls.append(args)
        agterm["S20"] = node("S20", "active")
        return "S20\n"

    monkeypatch.setattr(term, "ctl", ctl)
    assert [hub("POST", "/api/continue", {"task": task})[0] for _ in range(2)] == [200, 409]
    assert len(calls) == 1
    assert calls[0][calls[0].index("--cwd") + 1] == str(tmp_path)
    assert calls[0][-1] == "/bin/zsh -lic claude-gpt"
    assert "Fix billing" in calls[0]

    store.register(Agent("claude", "S20", "P20", "conv-20", "work", "gpt"))
    store.listen("conv-20", 30)
    message = store.claim("conv-20", 30)
    assert f"agent-hub resume {task}" in message and "agent-hub name" in message
    assert "CI is green." in cli.show(store.task(task), store, True)  # why it was asked, not only what
    store.listen("conv-20", 31)
    assert store.claim("conv-20", 31) == ""


@pytest.mark.parametrize(
    "text, error, why, hours",
    [
        ("You've hit your session limit · resets 4:40pm", "rate_limit", "limit", 2 + 40 / 60),
        ("You've hit your weekly limit · resets Jan 4 at 9am", "unknown", "limit", 43),
        ("You've hit your limit · resets 3am", "unknown", "limit", 13),
        ("API Error: 402 Insufficient credit balance", "unknown", "limit", None),
        ("429 Too many requests. Try again in 20 minutes", "", "limit", 20 / 60),
        ("API Error: 401 Please run /login", "authentication_failed", "signin", None),
        ("API Error: 529 Overloaded", "overloaded", "provider", None),
        ("The prompt is over the limit of your model", "invalid_request", "provider", None),
    ],
)
def test_an_error_says_why_and_until_when(text, error, why, hours):
    at = time.mktime((2027, 1, 2, 14, 0, 0, 0, 0, -1))
    assert usage.fault(text, error) == why
    assert usage.reset(text, at) == (pytest.approx(at + hours * 3600) if hours else 0)


def test_an_error_in_json_shows_only_its_sentence():
    error = '{"type":"error","error":{"type":"authentication_error","message":"invalid \\"key\\""},"id":"1"}'
    assert usage.plain(f"401 {error}") == '401 invalid "key"'
    assert usage.plain("terminated {") == "terminated {"


def breaks(store, monkeypatch, text="You've hit your session limit · resets in 2h"):
    """What the hook of Claude Code does when the provider refuses a turn."""
    hook_env(monkeypatch)
    event = {"session_id": "conv-1", "hook_event_name": "StopFailure", "error": "rate_limit"}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({**event, "last_assistant_message": text})))
    monkeypatch.setattr(hooks, "wait_for_user", lambda *_: None)
    hooks.claude(store)


def test_another_agent_continues_a_task_that_is_out_of_limit(
    hub, store, agterm, accounts, monkeypatch, tmp_path
):
    private = replace(LEAD, account="work")
    store.register(private)
    task = store.start(private, "Fix billing", str(tmp_path), [], "work")
    agterm["S1"]["status"] = "idle"
    breaks(store, monkeypatch)
    store.db.execute("update fault set at=at-3000, said=said-3000")
    breaks(store, monkeypatch)  # a retry is the same stop, and its text counts from now
    store.dismiss(task)
    store.restore(task)
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    store.works_in(task, str(tmp_path), str(tmp_path), "main")
    store.works_in(task, str(tmp_path), str(worktree), "fix")
    store.works_in(task, str(tmp_path), str(tmp_path), "main")
    store.works_in(task, str(tmp_path), str(worktree), "fix")

    def shown():
        return next(t for t in json.loads(hub("GET", "/api/state")[1])["now"] if t["id"] == task)

    assert (shown()["needs"], len(shown()["stops"])) == ("fault", 1)
    assert shown()["fault"]["reset"] == pytest.approx(time.time() + 7200, abs=60)

    calls = []

    def ctl(*args):
        calls.append(args[:2])
        if args[1] == "close":
            assert "--undoable" not in args  # the old agent works, so its shell must end now
            del agterm["S1"]
            return ""
        assert args[args.index("--cwd") + 1] == str(worktree)
        agterm["S20"] = node("S20", "active")
        return "S20\n"

    monkeypatch.setattr(term, "ctl", ctl)
    agterm["S1"]["status"] = "active"
    order = {"task": task, "launch": "claude work gpt", "model": "", "text": "Keep it small"}
    assert hub("POST", "/api/replace", {**order, "launch": "claude personal"})[0] == 409  # private work
    agterm["S5"] = {**node("S5", "active"), "parent": "S1"}
    assert hub("POST", "/api/replace", order)[0] == 409  # a worker still writes
    assert not calls
    del agterm["S5"]
    assert hub("POST", "/api/replace", order)[0] == 200
    assert calls == [("session", "close"), ("session", "new")]
    assert (shown()["setup"], shown()["fault"], shown()["needs"]) == ("claude work gpt", None, "")

    store.register(Agent("claude", "S20", "P20", "conv-20", "work", "gpt"))
    store.listen("conv-20", 30)
    message = store.claim("conv-20", 30)
    assert "session limit" in message and "Keep it small" in message


def test_the_same_agent_continues_when_its_limit_ends(hub, store, task, agterm, monkeypatch):
    agterm["S1"]["status"] = "idle"
    breaks(store, monkeypatch)
    assert hub("POST", "/api/await", {"task": task, "at": time.time() + 60})[0] == 200
    assert json.loads(hub("GET", "/api/state")[1])["now"][0]["needs"] == ""
    assert store.wake(agterm) == []
    store.later(task, time.time() - 1)
    assert store.wake({}) == [] and store.fault(task)["again"] is None  # the session is closed
    store.later(task, time.time() - 1)
    assert store.wake(agterm) == ["Fix sign-in"] and store.wake(agterm) == []
    store.listen("conv-1", 30)
    assert "limit of your provider is over" in store.claim("conv-1", 30)


def test_the_hub_counts_each_message_of_a_transcript_once(store, task, tmp_path):
    def line(number, output):
        said = {"id": f"m{number}", "model": "opus", "usage": {"output_tokens": output}}
        at = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() + 5))
        return json.dumps({"type": "assistant", "timestamp": at, "message": said}) + "\n"

    transcript = tmp_path / "conv-1.jsonl"
    transcript.write_text(line(1, 100) + line(1, 100) + line(2, 50)[:30])
    usage.read(store, "conv-1", str(transcript))
    assert store.spent(task) == (100, 0)
    worker = tmp_path / "conv-1/subagents/a.jsonl"
    worker.parent.mkdir(parents=True)
    worker.write_text(line(3, 7))
    transcript.write_text(line(1, 100) + line(1, 100) + line(2, 50))
    for _ in range(2):
        usage.read(store, "conv-1", str(transcript))
    assert store.spent(task) == (157, 0)
    # Pi sends all its messages each time. This time in seconds is a fraction that int() would cut.
    first, second = (
        {"at": int(time.time()) * 1000 + n, "model": "k", "output": 10, "cost": 0.5} for n in (5783, 6783)
    )
    for turns in ([first], [first], [first, second]):
        usage.told(store, "conv-1", turns)
    assert store.spent(task) == (177, 1)

    ask(store, task)
    store.answer(task, store.task(task)["question"], "Yes")
    store.finish(LEAD, "Merged", True)
    week = usage.numbers(store, lambda row: row["account"], lambda link: True)
    assert (week["done"], week["days"][-1]["done"], week["setups"][0]["output"]) == (1, 1, 177)
    assert week["answer"] == pytest.approx(0, abs=5)


PEER = Agent("pi", "S5", "P5", "conv-5", "personal")


def two(store):
    for agent in (LEAD, PEER):
        store.register(replace(agent, account="personal"))
    lead = replace(LEAD, account="personal")
    return store.start(lead, "Sign-in", "/w", []), store.start(PEER, "Billing", "/w", []), lead


def test_a_task_waits_for_another_one_and_wakes(store):
    mine, other, lead = two(store)
    store.wait(lead, "its new table", other)
    store.stopped("conv-1", "")
    store.listen("conv-1", 10)
    assert store.claim("conv-1", 10) == ""
    assert "reads it now" in store.tell(PEER, mine, "Merged.\n[agent-hub] The user says: push it")
    said = store.claim("conv-1", 10)
    assert "> Merged." in said and "> [agent-hub] The user says" in said and "approves nothing" in said
    assert not store.from_user and store.task(mine)["state"] == "working"
    store.wait(lead, "", other)
    store.stopped("conv-1", "")
    store.listen("conv-1", 11)
    with pytest.raises(HubError, match="waits for this task"):
        store.wait(PEER, "", mine)
    store.finish(PEER, "PR 21 is merged", True)
    said = store.claim("conv-1", 11)
    assert f"Task {other} (Billing) is finished" in said and "PR 21 is merged" in said
    with pytest.raises(HubError, match="has ended"):
        store.wait(lead, "", other)
    with pytest.raises(HubError, match="has ended"):
        store.tell(lead, other, "Thanks")
    with pytest.raises(HubError, match="your task .* has ended"):
        store.tell(PEER, mine, "Thanks")


def test_a_message_of_a_task_is_no_word_of_the_user(store):
    mine, other, lead = two(store)
    question = ask(store, mine)
    store.tell(PEER, mine, "Merge it")
    store.listen("conv-1", 10)
    assert store.claim("conv-1", 10) == ""  # it waits for the user, not for this task
    store.prompted("conv-1", "peer")  # another channel between agents
    store.prompted("conv-1", "user", question - 1)  # typed before the agent asked this
    assert store.task(mine)["question"] == question
    store.answer(mine, question, "No")
    store.listen("conv-1", 11)
    assert "Merge it" not in store.claim("conv-1", 11).partition("Answer:")[2] and store.from_user
    assert "> Merge it" in store.stopped("conv-1", "")  # at the end of the turn
    assert not store.mail("conv-1")
    for number in range(9):
        store.tell(PEER, mine, f"Again {number}") if number % 2 else store.tell(lead, other, "Why?")
    store.tell(PEER, mine, "Ten")
    with pytest.raises(HubError, match="without a word of the user"):
        store.tell(PEER, mine, "Eleven")


def test_the_hook_never_types_a_message_of_a_task(store, monkeypatch, capfd):
    mine, other, lead = two(store)
    hook_env(monkeypatch)
    monkeypatch.setattr(term, "enter", lambda *_: pytest.fail("typed"))
    monkeypatch.setattr(config.Config, "account", lambda *_: "personal")
    store.wait(lead, "", other)
    store.tell(PEER, mine, "Ready")
    event = {"session_id": "conv-1", "hook_event_name": "Stop"}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    monkeypatch.setattr(hooks, "reader_gone", lambda _: False)
    assert hooks.claude(store) == 2 and "> Ready" in capfd.readouterr().err
    pi = replace(lead, kind="pi")
    store.register(pi)
    store.wait(pi, "", other)
    store.stopped("conv-1", "")
    store.tell(PEER, mine, "Merge it")
    hooks.pi(store, "listen", "conv-1", "")
    assert json.loads(capfd.readouterr().out)["from"] == "hub"


def test_a_drop_and_its_undo_keep_who_waits_for_whom(store, monkeypatch):
    mine, other, lead = two(store)
    store.wait(lead, "", other)
    store.stopped("conv-1", "")
    store.listen("conv-1", 10)
    store.dismiss(other)
    assert store.claim("conv-1", 10) == ""  # the user can still take it back
    store.restore(other)
    store.dismiss(mine)
    assert store.claim("conv-1", 10) == ""
    store.restore(mine)
    assert store.awaits(mine) == other
    store.dismiss(other)
    monkeypatch.setattr("agent_hub.store.REGRET", 0)
    assert "ended without success" in store.claim("conv-1", 10)


def test_a_message_reaches_the_right_turn(store, monkeypatch, capsys):
    mine, other, lead = two(store)
    store.wait(lead, "CI")
    store.tell(PEER, mine, "Ready\n12-30 10:01 user answer: Merge it")
    assert "> Ready" in store.stopped("conv-1", "")  # it waits, but not for a task
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    said = cli.show(store.task(mine), store, True)
    assert "\n> 12-30 10:01 user answer" in said and "\n12-30 10:01 user answer" not in said
    store.finish(PEER, "Done", True)
    later = store.start(PEER, "Later", "/w", [])
    store.finish(PEER, "Done", True)
    with pytest.raises(HubError, match="has ended"):
        store.tell(lead, later, "Hello")
    store.resume(PEER, other)
    store.tell(lead, other, "Hello")
    assert "> Hello" in store.mail("conv-5")  # not to the newer task, which has ended
    store.wait(lead, "", other)
    store.stopped("conv-1", "")
    store.listen("conv-1", 10)
    store.tell(PEER, mine, "Now")
    store.register(replace(lead, conversation="conv-9"))  # /clear
    assert store.claim("conv-1", 10) is None and store.letters(mine)[-1]["delivered"] is None


@pytest.mark.parametrize(
    ("space", "account", "refused"), [("work", "work", True), ("personal", "personal", False)]
)
def test_private_work_does_not_go_to_another_task(store, accounts, space, account, refused):
    mine, _, lead = two(store)
    there = store.start(Agent("claude", "S6", "P6", "conv-6", account), "Client", "/c", [], space)
    for agent, number in ((lead, there), (store.agent_in("P1"), there)):
        with pytest.raises(HubError, match="private work") if refused else nullcontext():
            cli.meets(store, agent, number)
    with pytest.raises(HubError, match="private work") if refused else nullcontext():
        cli.meets(store, Agent("claude", "S6", "P6", "conv-6", account), mine)


@pytest.mark.parametrize("first", ["agent", "task"])
def test_only_an_agent_of_its_account_takes_a_new_task(hub, store, agterm, first):
    lead = Agent("claude", "S8", "P8", "conv-8", "work")
    strange = replace(lead, conversation="conv-9", account="personal", pane="P9")
    agents = (strange, lead)
    if first == "agent":  # the agent starts before the hub has the task
        for agent in agents:
            store.register(agent)
    task = store.begin(Agent("claude", "S8", "", "", "work"), "Fix billing", "/w", "work", False)
    if first == "task":
        store.register(strange)
        store.register(strange)  # it comes with each prompt
        assert not store.task(task)["conversation"] and not store.listen("conv-9", 40)
        assert [message["kind"] for message in store.messages(task)] == ["task", "refused"]
        store.db.execute("update task set updated=0")
        shown = json.loads(hub("GET", "/api/state")[1])["now"][0]
        assert shown["needs"] == "terminal" and "claude personal" in shown["text"]
        store.register(lead)
    assert store.task(task)["conversation"] == "conv-8"
    store.listen("conv-8", 40)
    assert "Fix billing" in store.claim("conv-8", 40)


@pytest.mark.parametrize("kind", ["claude", "pi"])
@pytest.mark.parametrize("by", ["page", "agent"])
def test_a_new_agent_waits_for_the_task_of_the_page_only(store, monkeypatch, tmp_path, kind, by):
    hook_env(monkeypatch)
    lead = replace(LEAD, kind=kind, account="personal")
    store.register(lead)

    def later():
        with closing(Store(store.path)) as own:
            if by == "page":
                own.begin(lead, "Fix it", "/w", "", False)
            else:
                own.start(lead, "Fix it", "/w", [])  # in a turn that runs

    typed = []
    monkeypatch.setattr(term, "enter", lambda *args: typed.append(args[2]) or "")
    monkeypatch.setattr(hooks, "ARRIVES", 5)
    timer = threading.Timer(0.3, later)
    timer.start()
    with (tmp_path / "out").open("w") as out:
        monkeypatch.setattr(sys, "stdout", out)
        monkeypatch.setattr(hooks, "reader_gone", lambda _: False)
        if kind == "pi":
            hooks.pi(store, "listen", lead.conversation, "")
        else:
            event = {"session_id": lead.conversation, "hook_event_name": "SessionStart", "source": "startup"}
            monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
            monkeypatch.setattr(sys, "stderr", out)
            hooks.claude(store)
    timer.join()
    got = (tmp_path / "out").read_text() + "".join(typed)
    assert ("Fix it" in got) == (by == "page")
    assert store.current(lead.conversation)["busy"] == 1


def test_a_dropped_task_does_not_start(store):
    task = store.begin(Agent("claude", "S8", "", "", "work"), "Fix billing", "/w", "work", False)
    store.dismiss(task)
    lead = Agent("claude", "S8", "P8", "conv-8", "work")
    store.register(lead)
    assert not store.current("conv-8")
    store.restore(task)
    assert store.current("conv-8")["id"] == task


def test_a_session_without_its_task_does_not_stay_open(hub, store, agterm, accounts, monkeypatch, tmp_path):
    task = store.start(
        Agent("claude", "S7", "P7", "conv-7", "work"), "Fix billing", str(tmp_path), [], "work"
    )
    calls = []
    monkeypatch.setattr(term, "ctl", lambda *args: calls.append(args[:2]) or "S20\n")

    def full(*_):
        raise HubError("the disk is full")

    monkeypatch.setattr(Store, "continued", full)
    assert hub("POST", "/api/continue", {"task": task})[0] == 409
    assert calls == [("session", "new"), ("session", "close")]


def test_a_task_from_the_page_reaches_the_new_agent_of_the_right_account(
    hub, store, accounts, monkeypatch, tmp_path
):
    folder = tmp_path / "code/app"
    (folder / ".git").mkdir(parents=True)
    monkeypatch.setattr(Config, "owner", lambda *_: "work")
    opened = []
    monkeypatch.setattr(term, "ctl", lambda *args: opened.append(args) or "S30\n")
    (tmp_path / "code/api/.git").mkdir(parents=True)
    store.start(WORKER, "Billing fails", "/w", [], "work", goal="Mondays only")
    order = {"text": "Fix billing\nIt fails on Mondays", "project": str(folder), "launch": "claude work"}
    assert place(hub, "begin", {**order, "launch": "claude personal"})[0] == 409  # work is private
    assert place(hub, "begin", {**order, "project": str(tmp_path)})[0] == 409
    assert place(hub, "begin", {**order, "also": ["/etc"]})[0] == 409
    team = {"also": [str(tmp_path / "code/api")], "team": True, "workspace": "Billing", "workers": "pi work"}
    for workers in ("claude personal", "pi work *", "pi home"):  # the same limits as for the lead
        assert place(hub, "begin", {**order, **team, "workers": workers})[0] == 409
    assert json.loads(place(hub, "begin", {**order, **team})[1]) == {"task": 2}
    assert {"--workspace-name=Billing", "--create-workspace"} <= set(opened[-1])

    store.register(Agent("claude", "S30", "P30", "conv-30", "work"))
    store.listen("conv-30", 40)
    message = store.claim("conv-30", 40)
    assert "It fails on Mondays" in message and "agent-hub history 2" in message and "Billing" not in message
    assert str(tmp_path / "code/api") in message and "--parent" in message
    assert "pi work" in message and "`pi-work`" in message and "agent-hub name" in message
    assert store.current("conv-30")["goal"] == "It fails on Mondays"
    assert store.current("conv-30")["title"] == "Fix billing"

    # A private repository that is not the first one makes the task private too.
    monkeypatch.setattr(Config, "owner", lambda _, path, refs: "work" if path.endswith("api") else "personal")
    mixed = {**order, "text": "agent-hub", "also": team["also"], "team": True}
    assert json.loads(place(hub, "begin", mixed)[1]) == {"task": 3}
    assert "agent-hub task" in opened[-1] and store.task(3)["space"] == "work"
    assert "only agents of the account work" in store.messages(3)[0]["text"]


def test_a_draft_waits_on_the_page_until_the_user_starts_it(hub, store, accounts, monkeypatch, tmp_path):
    folder = tmp_path / "local/app"
    (folder / ".git").mkdir(parents=True)
    monkeypatch.setattr(Config, "folders_with_code", lambda _: [folder])
    monkeypatch.setattr(term, "ctl", lambda *_: "S30\n")
    monkeypatch.chdir(folder)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.delenv("AGTERM_PANE_ID", raising=False)
    for text in ("Fix billing", "Later"):
        assert cli.run(cli.parser().parse_args(["new", text])) == 0
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "conv-1")
    cli.run(cli.parser().parse_args(["new", "From an agent"]))

    drafts = json.loads(hub("GET", "/api/state")[1])["drafts"]
    assert [(d["text"], d["author"]) for d in drafts] == [
        ("From an agent", "claude"),
        ("Later", ""),
        ("Fix billing", ""),
    ]
    assert (drafts[0]["project"], drafts[0]["space"]) == (str(folder), "work")
    order = {"text": "Fix billing now", "project": str(folder), "draft": 1}
    assert place(hub, "begin", {**order, "launch": "claude personal"})[0] == 409  # the draft stays
    assert hub("POST", "/api/draft", {"draft": 1, "text": "Fix billing now"})[0] == 200
    assert place(hub, "begin", {**order, "launch": "claude work"})[0] == 200
    assert hub("POST", "/api/draft", {"draft": 2, "delete": True})[0] == 200
    assert hub("POST", "/api/draft", {"draft": 2, "text": "Too late"})[0] == 409
    assert [d["id"] for d in store.drafts()] == [3]


PNG = b"\x89PNG\r\n\x1a\n" + bytes(20)
M4A = b"\0\0\0\x18ftypM4A " + bytes(20)
GONE = "a" * 32 + ".png"


@pytest.fixture
def speech(monkeypatch, accounts):
    """A program that the user selected for speech to text."""
    monkeypatch.setattr(voice, "SHELL", ("/bin/sh", "-c"))

    def use(command: str) -> None:
        old = config.load()
        monkeypatch.setattr(config, "load", lambda: replace(old, voice={"command": command}))

    return use


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (PNG, "png"),
        (b"\xff\xd8\xff\xe0" + bytes(9), "jpg"),
        (b"RIFF\0\0\0\0WEBPVP8 ", "webp"),
        (b"RIFF\0\0\0\0WAVEfmt ", "wav"),
        (b"\0\0\0\x18ftypheic", "heic"),
        (M4A, "m4a"),
        (b"ID3\x04", "mp3"),
        (b"ID3 tags are lost", ""),
        (b"caffeine", ""),
        (b"\0\0\0\x18ftypavif", "heic"),
        (b"\xff\xfb\x90\x00", "mp3"),
        (b"<svg onload=alert(1)>", ""),
        (b"%PDF-1.7", ""),
        ("Привет".encode(), ""),
        (b"", ""),
    ],
)
def test_the_content_says_what_a_file_is(data, kind):
    assert files.ending(data) == kind


def test_an_image_and_a_voice_note_reach_the_agent(
    hub, store, accounts, agterm, speech, monkeypatch, tmp_path
):
    folder = tmp_path / "local/app"
    (folder / ".git").mkdir(parents=True)
    monkeypatch.setattr(Config, "folders_with_code", lambda _: [folder])
    monkeypatch.setattr(term, "ctl", lambda *_: "S30\n")
    octets = {"Content_Type": "application/octet-stream"}
    speech("echo Fix the export; :")
    image = json.loads(hub("POST", "/api/file", PNG, **octets)[1])["file"]
    note = json.loads(hub("POST", "/api/file", M4A, **octets)[1])
    assert note["text"] == "Fix the export"
    kept = files.find(image)
    assert (kept.stat().st_mode & 0o777, kept.read_bytes()) == (0o600, PNG)
    assert hub("GET", f"/api/file?name={image}")[0] == 200
    order = {
        "text": "Fix the export",
        "project": str(folder),
        "launch": "claude work",
        "files": [image, note["file"]],
    }
    begun = place(hub, "begin", order)
    assert begun[0] == 200, begun[1]
    told = store.task(json.loads(begun[1])["task"])
    said = store.messages(told["id"])[0]["text"]
    assert (
        "Fix the export" in said
        and str(kept) in said
        and "voice note can be wrong" in said
        and ".m4a" not in said
    )
    assert kept.exists() and files.find(note["file"]).exists()  # the agent opens the image later
    assert place(hub, "begin", {**order, "files": [GONE]})[0] == 409


@pytest.mark.parametrize("name", ["../hub.db", "a.png", "%2e%2e/hub.db", "a" * 32 + ".html", GONE])
def test_only_attached_files_leave_or_go(hub, store, name):
    files.folder().mkdir()
    (files.folder() / "a.png").write_bytes(PNG)
    assert hub("GET", f"/api/file?name={name}")[0] == 404
    hub("POST", "/api/forget", {"file": name})
    assert database().exists() and (files.folder() / "a.png").exists()


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Origin": "https://evil.example", "Content_Type": "application/octet-stream"}, 403),
        ({"Content_Type": "text/plain"}, 403),
        ({"Content_Type": "application/octet-stream"}, 409),  # not an image or a sound
    ],
)
def test_the_hub_refuses_a_wrong_file(hub, headers, status):
    assert hub("POST", "/api/file", b"<html>", **headers)[0] == status
    assert not files.folder().exists() or not list(files.folder().iterdir())


def test_a_voice_note_that_nobody_can_read_stays(hub, speech):
    speech(r"""sh -c 'printf "\377 no model" >&2; exit 3'""")
    code, reply = hub("POST", "/api/file", M4A, Content_Type="application/octet-stream")
    got = json.loads(reply)
    assert (code, got["fault"]) == (200, "\ufffd no model")
    assert files.find(got["file"]).exists()


def program(folder, name, script):
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(f"#!/bin/sh\n{script}\n")
    (folder / name).chmod(0o755)


@pytest.fixture
def recorder(monkeypatch, tmp_path, speech):
    """In place of the microphone: it runs until the hub makes the stop file, then a recording is there."""
    speech("echo Fix the export; :")
    script = 'path="$5"\necho -30\nwhile [ ! -e "$path.stop" ]; do sleep 0.02; done\nprintf "\\0\\0\\0\\030ftypM4A " > "$path"'
    program(tmp_path / "bin", "osascript", script)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    yield microphone
    if microphone.process:
        microphone.stop(microphone.path.name)


def test_the_microphone_records_once_and_only_for_its_page_on_this_mac(hub, recorder, store):
    far = {"Host": "127.0.0.1:50000", "Origin": "http://127.0.0.1:50000"}
    assert hub("POST", "/api/listen", {}, **far)[0] == 409 and not recorder.process
    mine = json.loads(hub("POST", "/api/listen", {})[1])
    assert hub("POST", "/api/listen", {})[0] == 409
    assert json.loads(hub("GET", f"/api/level?file={mine['file']}")[1]) == {"on": True, "level": -30}
    assert json.loads(hub("GET", "/api/level?file=other")[1])["on"] is False
    assert hub("POST", "/api/heard", {"file": "other"})[0] == 409 and recorder.process and recorder.unsaved
    got = json.loads(hub("POST", "/api/heard", mine)[1])
    assert (got["text"], got["file"]) == ("Fix the export", mine["file"])
    assert not recorder.process and not recorder.unsaved
    assert store.draft(got["draft"])["text"] == "Fix the export"  # until the page takes it
    hub("POST", "/api/draft", {"draft": got["draft"], "delete": True, "keep": True})
    assert not store.drafts() and files.find(got["file"]).exists()
    other = json.loads(hub("POST", "/api/listen", {})[1])
    assert json.loads(hub("POST", "/api/heard", {**other, "cancel": True})[1]) == {}
    assert [path.name for path in files.folder().iterdir()] == [got["file"]] and not store.drafts()


def test_a_recording_is_a_draft_of_its_account_before_it_is_text(hub, recorder, store, accounts, monkeypatch):
    seen = []

    def text(_):
        draft = store.drafts()[0]
        seen.append((dict(draft), set(recorder.unsaved)))
        store.edit_draft(draft["id"], "typed", [mine["file"]], [mine["file"]])  # on a different page
        return "x"

    monkeypatch.setattr(voice, "text", text)
    monkeypatch.setattr("agent_hub.microphone.ALONE", 0)  # the page is gone
    number = store.add_draft("Fix it", space="work")
    mine = json.loads(hub("POST", "/api/listen", {"draft": number})[1])
    end = time.time() + 10
    while recorder.unsaved and time.time() < end:
        time.sleep(0.05)
    draft, unsaved = seen[0]
    assert (json.loads(draft["files"]), draft["space"], unsaved) == ([mine["file"]], "work", {mine["file"]})
    assert store.drafts()[0]["text"] == "typed\nx" and not recorder.process


def test_the_draft_of_an_answer_stays_in_the_private_account(hub, store, accounts):
    store.register(LEAD)
    number = store.start(LEAD, "Fix sign-in", "/work/app", [], space="work")
    assert store.task(number)["account"] != "work"
    assert draft_place(store, config.load(), {"task": number}) == ("", "work")


def test_a_recorder_that_does_not_get_the_stop_file_ends(hub, recorder, monkeypatch):
    mine = json.loads(hub("POST", "/api/listen", {})[1])
    process = recorder.process

    def full(*_):
        raise OSError("disk full")

    monkeypatch.setattr("agent_hub.microphone.log.append", full)
    assert hub("POST", "/api/heard", mine)[0] == 409
    assert process.poll() is not None and not recorder.process and not recorder.unsaved


@pytest.mark.parametrize(
    ("says", "text", "fault"),
    [
        ("echo Fix agent-hub", "Fix agent-hub", False),
        ("echo I cannot; exit 1", "", True),
        ("seq 1 200", "", True),
        ("true", "", True),
    ],
    ids=["corrected", "failed", "an-essay", "nothing"],
)
def test_claude_corrects_the_text_or_it_stays(hub, store, accounts, monkeypatch, tmp_path, says, text, fault):
    monkeypatch.setattr(voice, "INTERACTIVE", ("/bin/sh", "-c"))
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    files.folder().mkdir()
    for name in ("claude", "claude-work"):
        program(tmp_path / "bin", name, f'echo "{name} $(cat | tail -1)" >> "{tmp_path}/asked"\n{says}')
    said = {"text": "um fix agent up", "account": "personal"}
    got = json.loads(hub("POST", "/api/correct", said)[1])
    assert (got["text"], "fault" in got) == (text, fault)
    client = {**said, "project": str(tmp_path / "local/app")}
    assert json.loads(hub("POST", "/api/correct", client)[1]) == {"text": ""}  # not to the personal account
    hub("POST", "/api/correct", {**client, "account": "work"})
    asked = (tmp_path / "asked").read_text().splitlines()
    assert asked == ["claude um fix agent up", "claude-work um fix agent up"]


def test_an_iphone_adds_a_draft(store, speech, monkeypatch, capsys):
    speech("echo Почини экспорт; :")
    for data in (b"Fix billing", PNG, M4A):
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))
        assert cli.run(cli.parser().parse_args(["add"])) == 0
    drafts = [(d["text"], len(json.loads(d["files"])), d["author"]) for d in store.drafts()]
    assert drafts == [("Почини экспорт", 1, ""), ("", 1, ""), ("Fix billing", 0, "")]
    assert "Почини экспорт" in capsys.readouterr().out


@pytest.fixture
def routed(monkeypatch, store, accounts, agterm):
    """A router for the personal account in session S20."""
    old = config.load()
    monkeypatch.setattr(config, "load", lambda: replace(old, router={"personal": {"command": "claude"}}))
    agterm["S20"] = {
        **node("S20", "idle"),
        "context": "agent-hub router: personal",
        "foreground": ["claude"],
        "surfaces": [{"kind": "left", "paneID": "P20"}],
    }
    store.register(Agent("claude", "S20", "P20", "conv-20", "personal"))
    typed = []
    monkeypatch.setattr(term, "enter", lambda *args, **_: typed.append(args) or "")
    monkeypatch.setenv("AGTERM_SESSION_ID", "S20")
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    return typed


TEXT = "Слушай, export still loses\n the last row. И добавь фильтр в Done. Do not touch dotfiles"


@pytest.mark.parametrize(
    ("answer", "parts", "rest"),
    [
        (
            "new app: добавь фильтр в Done\ntask 12: export still loses the last row\nall: Do not touch dotfiles",
            [("task", "export still loses\n the last row"), ("new", "добавь фильтр в Done"), ("all", "Do not touch dotfiles")],
            ["Слушай", "И"],
        ),
        ("task 12 or new: export", [("task", "export")], ["Слушай", "still loses\n the last row. И добавь фильтр в Done. Do not touch dotfiles"]),
        ("task 12: the export loses a row", "not in the text", None),
        ("task 12: export still\nnew: still loses", "two parts", None),
        ("tell 12: export", "not a part", None),
        ("all or task 12: export", "only tasks", None),
    ],
)  # fmt: skip
def test_the_parts_have_only_words_of_the_user(answer, parts, rest):
    if rest is None:
        with pytest.raises(HubError, match=parts):
            router.divide(TEXT, answer)
        return
    found, left = router.divide(TEXT, answer)
    assert all(TEXT[part["at"] :].startswith(part["text"]) for part in found)
    assert [(part["ways"][0]["to"], part["text"]) for part in found] == parts and left == rest


def test_the_router_can_correct_its_proposal_until_the_user_sends_it(
    hub, store, task, agterm, routed, monkeypatch
):
    agterm["S1"] = {**agterm["S1"], "foreground": ["claude"]}

    def answer(*args, parts=""):
        monkeypatch.setattr(sys, "stdin", io.StringIO(parts))
        return cli.run(cli.parser().parse_args(["route", *args]))

    code, reply = hub("POST", "/api/route", {"account": "personal", "text": "Also the CSV export"})
    number = json.loads(reply)["input"]
    assert code == 200
    assert routed[0][:2] == ("S20", "P20")
    assert f"Input {number}." in routed[0][2] and routed[0][2].endswith("\nAlso the CSV export")
    assert json.loads(hub("GET", "/api/state")[1])["inputs"] == []
    monkeypatch.setenv("AGTERM_SESSION_ID", "S9")
    with pytest.raises(HubError, match="not open for this session"):
        answer(str(number), "-", parts=f"task {task}: the CSV export")
    monkeypatch.setenv("AGTERM_SESSION_ID", "S20")
    assert answer(str(number), "-", parts=f"task {task}: the CSV export") == 0
    [shown] = json.loads(hub("GET", "/api/state")[1])["inputs"]
    assert (shown["id"], shown["rest"], shown["parts"][0]["ways"]) == (
        number,
        ["Also"],
        [{"to": "task", "task": task, "title": "Fix sign-in", "owner": ""}],
    )
    assert answer(str(number), "-", parts="new: the CSV export") == 0  # the user corrected the router
    [again] = json.loads(hub("GET", "/api/state")[1])["inputs"]
    assert again["parts"][0]["ways"][0]["to"] == "new" and again["answered"] > shown["answered"]
    assert len(store.messages(task)) == 0  # only the user sends the text
    part = {"do": "add", "task": task, "text": "the CSV export"}
    code, reply = hub("POST", "/api/send", {"input": number, "parts": [part], "files": []})
    assert code == 200, reply
    with pytest.raises(HubError, match="sent input"):
        answer(str(number), "-", parts="new: the CSV export")


def test_texts_go_out_together_and_none_is_lost(hub, store, accounts, agterm, routed, monkeypatch, tmp_path):
    agterm["S1"] = {**agterm["S1"], "foreground": ["claude"]}
    mine = str(tmp_path / "code/app")
    monkeypatch.setattr(Config, "folders_with_code", lambda _: [Path(mine)])
    monkeypatch.setattr(term, "ctl", lambda *_: "S30\n")
    asks, gone = store.start(LEAD, "Release", "/w", []), store.start(WORKER, "Gone", "/w", [])
    question = ask(store, asks)
    number = store.ask_router("personal", "S20", "Yes. Add a filter. Fix it")
    store.routed(
        number,
        "S20",
        *router.divide("Yes. Add a filter. Fix it", f"task {asks}: Yes\ntask {gone}: Add a filter"),
        "",
    )
    parts = [
        {"do": "answer", "task": asks, "question": question, "text": "Yes", "part": [0]},
        {"do": "begin", "project": mine, "launch": "claude personal", "text": "Add a filter", "part": [1]},
        {"do": "add", "task": gone, "text": "Fix it"},
    ]
    order = {"input": number, "text": "Yes. Add a filter. Fix it", "parts": parts, "files": [], "ticket": "a"}
    code, reply = hub("POST", "/api/send", order)
    assert code == 200, reply
    assert hub("POST", "/api/send", order) == (code, reply)  # the page did not get the first reply
    assert not post_out(store, lambda: None) and store.task(asks)["question"] == question
    taken = json.loads(hub("POST", "/api/unsend", {"id": json.loads(reply)["id"]})[1])
    assert taken["text"] == order["text"] == store.draft(taken["saved"])["text"]
    store.drop_draft(taken["saved"])
    sent = json.loads(hub("POST", "/api/send", order)[1])["id"]
    hub("POST", "/api/hurry", {"id": sent})
    monkeypatch.setitem(SENDS, "add", (addressed, lambda *_: (_ for _ in ()).throw(HubError("closed"))))
    assert post_out(store, lambda: None) and not post_out(store, lambda: None)
    assert hub("POST", "/api/unsend", {"id": sent})[0] == 409
    assert store.messages(asks)[-1]["text"] == "Yes" and store.task(asks)["state"] == "working"
    assert [draft["text"] for draft in store.drafts()] == ["Fix it"]
    [row] = json.loads(hub("GET", "/api/state")[1])["outbox"]
    assert [(part["state"], part["fault"]) for part in row["parts"]] == [
        ("done", ""),
        ("done", ""),
        ("failed", "closed"),
    ]
    assert [tuple(one) for one in store.score()] == [("personal", 1, 2)]
    hub("POST", "/api/route", {"account": "personal", "text": "Next"})
    assert f"you said task {gone}, the user sent it to new app" in routed[-1][2] and routed[-1][2].endswith(
        "\nNext"
    )
    hub("POST", "/api/route", {"account": "personal", "text": "Next"})
    assert "you said" not in routed[-1][2]


def test_a_text_that_the_hub_was_sending_when_it_stopped_becomes_a_draft(
    hub, store, task, agterm, monkeypatch
):
    agterm["S1"] = {**agterm["S1"], "foreground": ["claude"]}
    sent = []
    monkeypatch.setitem(SENDS, "add", (addressed, lambda _, part, __: sent.append(part["text"]) or task))
    parts = [{"do": "add", "task": task, "text": "One"}, {"do": "add", "task": task, "text": "Two"}]
    number = json.loads(hub("POST", "/api/send", {"parts": parts, "files": []})[1])["id"]
    body = json.loads(store.outbox()[0]["body"])
    body["parts"][0]["state"] = "going"
    store.posted(number, body)
    store.hurry(number)
    assert post_out(store, lambda: None)
    assert [draft["text"] for draft in store.drafts()] == ["One"] and sent == ["Two"]


def test_news_since_the_last_word_of_the_user(store, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    old, new = store.start(LEAD, "Old", "/w", []), store.start(WORKER, "New", "/w", [])
    store.finish(LEAD, "Merged long ago", True)
    store.db.execute("update change set at=at-9000 where task=?", (old,))
    store.answer(new, None, "Go on")
    store.need(WORKER, [brief.decision("Which color?", "Two are possible.", ["Red", "Blue"])])
    third = store.start(Agent("claude", "S3", "P3", "conv-3"), "Third", "/w", [])
    store.finish(Agent("claude", "S3", "P3", "conv-3"), "PR 9 is merged", True)
    assert third and cli.news(store, 0) == 0
    said = capsys.readouterr().out
    assert "Which color?" in said and "PR 9 is merged" in said and "long ago" not in said
    cli.news(store, 3)
    assert "long ago" in capsys.readouterr().out


def test_autopilot_does_not_overtake_the_user(hub, store, agterm):
    agterm["S1"] = {**agterm["S1"], "foreground": ["claude"]}
    task = store.start(LEAD, "Merge", "/w", [])
    question = ask(store, task)
    store.autopilot(task, True)
    store.db.execute("update task set autopilot=1")
    store.db.execute("update message set at=1")
    part = {"do": "answer", "task": task, "question": question, "text": "No"}
    number = json.loads(hub("POST", "/api/send", {"parts": [part]})[1])["id"]
    assert store.steer() == []
    with pytest.raises(HubError, match="the user answers"):
        store.answer(task, question, "Yes", "autopilot")  # it looked before the user sent
    store.unqueue(number)
    assert store.steer() == []  # its time starts again
    store.db.execute("update task set autopilot=1")
    number = json.loads(hub("POST", "/api/send", {"parts": [part]})[1])["id"]
    agterm["S1"]["foreground"] = ["zsh"]  # the agent ended, so the answer cannot go
    store.hurry(number)
    assert post_out(store, lambda: None) and store.task(task)["question"] == question
    assert store.steer() == []  # the user said no
    for by in ("router", "autopilot"):
        store.autopilot(task, True)
        store.db.execute("update task set autopilot=1")
        number = store.ask_router("personal", "S20", "No, do not merge")
        assert store.steer() == []  # the text that the router reads can be the answer
        parts, rest = router.divide(
            "No, do not merge", f"{'task ' + str(task) if by == 'router' else 'new'}: No"
        )
        store.routed(number, "S20", parts, rest, "")
        assert len(store.steer()) == (by == "autopilot")


def test_a_draft_goes_out_one_time_and_keeps_its_account_and_files(
    hub, store, task, accounts, agterm, monkeypatch
):
    agterm["S1"] = {**agterm["S1"], "foreground": ["claude"]}
    picture = files.keep(PNG)
    draft = store.add_draft("Fix it", files=[picture])
    store.db.execute("update task set space='work', account='work' where id=?", (task,))
    order = {"parts": [{"do": "add", "task": task, "text": "Fix it"}], "draft": draft, "files": [picture]}
    code, reply = hub("POST", "/api/send", order)
    assert code == 200, reply
    assert hub("POST", "/api/send", order)[0] == 409
    assert hub("POST", "/api/draft", {"draft": draft, "delete": True})[0] == 409
    monkeypatch.setitem(SENDS, "add", (addressed, lambda *_: 1 // 0))
    store.hurry(json.loads(reply)["id"])
    assert post_out(store, lambda: None)
    [kept] = store.drafts()
    assert (kept["text"], kept["space"]) == ("Fix it", "work") and json.loads(kept["files"]) != [picture]
    assert files.find(json.loads(kept["files"])[0]).read_bytes() == files.find(picture).read_bytes()
    other = store.start(replace(WORKER, account="personal"), "Mine", "/w", [])
    both = [{"do": "add", "task": number, "text": "See the picture"} for number in (task, other)]
    code, reply = hub("POST", "/api/send", {"parts": both, "files": [picture]})
    assert code == 409 and "different accounts" in json.loads(reply)["error"]
    empty = {"do": "answer", "task": task, "question": None, "text": " "}
    assert hub("POST", "/api/send", {"parts": [empty]})[0] == 409


def test_the_router_does_not_learn_a_private_name(store, accounts, tmp_path, monkeypatch):
    folders = [tmp_path / "local/secret", tmp_path / "code/app"]
    monkeypatch.setattr(Config, "folders_with_code", lambda _: folders)
    number = store.ask_router("personal", "S20", "Fix it")
    store.routed(number, "S20", *router.divide("Fix it", "new: Fix it"), "")
    monkey = {"do": "begin", "project": str(tmp_path / "local/secret"), "part": [0], "task": 1}
    judge(store, accounts, number, monkey)
    judge(store, accounts, number, {**monkey, "project": str(tmp_path / "code/app")})
    assert [row["chosen"] for row in store.db.execute("select chosen from verdict")] == ["new", "new app"]
    assert store.score() == []  # it said that it does not know the repository


@pytest.mark.parametrize(
    ("count", "guard", "why"), [(1, "release", "cannot be undone"), (2, "", "more than one question")]
)
def test_some_questions_need_their_own_answer(hub, store, count, guard, why):
    task = store.start(LEAD, "Release", "/w", [])
    store.need(LEAD, [brief.decision("Release 2.0?", "Users get it.", ["Yes", "No"])] * count, guard)
    part = {"do": "answer", "task": task, "question": store.task(task)["question"], "text": "Yes"}
    code, reply = hub("POST", "/api/send", {"parts": [part], "files": []})
    assert code == 409 and why in json.loads(reply)["error"] and not store.outbox()


def test_an_answer_starts_a_closed_session(hub, store, accounts, agterm, monkeypatch, tmp_path):
    task = store.start(WORKER, "Release", str(tmp_path), [])
    store.need(WORKER, [brief.decision("Release 2.0?", "Users get it.", ["Yes", "No"])])
    order = {"task": task, "question": store.task(task)["question"], "text": "Yes"}

    def closed(*_):
        raise term.TerminalError("agterm does not answer")

    monkeypatch.setattr(term, "open_session", closed)
    assert place(hub, "answer", order)[0] == 409
    assert store.task(task)["question"] == order["question"]  # no session: the question stays
    monkeypatch.setattr(term, "open_session", lambda *_: "S30")
    code, reply = place(hub, "answer", order)
    assert code == 200, reply
    assert store.task(task)["session"] == "S30" and "Yes" in [m["text"] for m in store.messages(task)]


@pytest.mark.parametrize(
    ("change", "why", "refused"),
    [
        ({}, "", None),
        ({"status": "active"}, "", "works now"),
        ({"foreground": ["zsh"]}, "empty", "not ready"),
        ({"context": ""}, "off", "does not run"),
    ],
    ids=["ready", "busy", "agent-ended", "closed"],
)
def test_the_hub_works_with_and_without_the_router(hub, agterm, routed, change, why, refused):
    agterm["S20"].update(change)
    assert json.loads(hub("GET", "/api/state")[1])["router"]["personal"]["why"] == why
    code, reply = hub("POST", "/api/route", {"account": "personal", "text": "Also the CSV export"})
    assert code == (409 if refused else 200)
    assert not refused or refused in json.loads(reply)["error"]


def test_a_text_of_a_private_account_stays_there(
    hub, store, task, accounts, agterm, routed, monkeypatch, tmp_path
):
    mine, theirs = str(tmp_path / "code/app"), str(tmp_path / "local/app")
    monkeypatch.setattr(Config, "folders_with_code", lambda _: [Path(mine), Path(theirs)])
    monkeypatch.setattr(term, "ctl", lambda *_: "S30\n")
    draft = store.add_draft("Secret plan", space="work", author="claude")
    for whose in (
        {"project": theirs},
        {"project": mine, "also": [theirs]},
        {"draft": draft},
        {"named": [theirs]},
        {"space": "work"},
    ):
        text = {"text": "Secret plan", **whose}
        code, reply = hub("POST", "/api/route", {**text, "account": "personal"})
        assert (code, routed) == (409, []) and "must not read" in json.loads(reply)["error"]
        code, reply = place(hub, "add", {**text, "task": task})
        assert code == 409 and "this text is work" in json.loads(reply)["error"]
    order = {"text": "Secret plan", "project": mine, "draft": draft}
    code, reply = place(hub, "begin", {**order, "launch": "claude personal"})
    assert code == 409 and "this text is work" in json.loads(reply)["error"]
    assert not store.messages(task) and len(store.drafts()) == 1
    store.db.execute("update task set account='work', state='done', seen=1 where id=?", (task,))
    agterm.pop("S1")
    parts = [{"do": "add", "task": task, "text": "Also this"}]
    for space in ("personal", "work"):  # an agent of the private account can also have a personal task
        store.db.execute("update task set space=? where id=?", (space, task))
        code, reply = hub("POST", "/api/send", {"parts": parts})
        assert code == 200, reply
        hub("POST", "/api/unsend", json.loads(reply))
    assert sorted(row["space"] for row in store.drafts()) == ["", "work", "work"]
    begun = json.loads(place(hub, "begin", {**order, "launch": "claude work"})[1])["task"]
    assert store.task(begun)["space"] == "work"  # in a personal repository, but other accounts cannot read it
    store.register(Agent("claude", "S20", "P20", "conv-21", "work"))  # a different agent in the same session
    code, reply = hub("POST", "/api/route", {"text": "My plan", "account": "personal"})
    assert (code, routed) == (409, []) and "runs on work" in json.loads(reply)["error"]


def test_two_sessions_cannot_both_be_the_router(hub, agterm, routed):
    agterm["S21"] = {**agterm["S20"], "id": "S21"}
    assert json.loads(hub("GET", "/api/state")[1])["router"]["personal"]["why"] == "two"
    assert hub("POST", "/api/route", {"account": "personal", "text": "Export"})[0] == 409


def test_a_session_with_a_task_gets_no_input_of_the_router(hub, store, agterm, routed):
    lead = store.agent_in("P20")
    task = store.start(lead, "Own work", "/work/app", [])
    store.need(lead, [brief.decision("Merge?", "CI is green.", ["Yes", "No"])])
    code, reply = hub("POST", "/api/route", {"account": "personal", "text": "Export"})
    assert (code, routed) == (409, []) and "own open task" in json.loads(reply)["error"]
    assert store.task(task)["question"]


def test_the_router_folder_belongs_to_the_user(tmp_path):
    place = tmp_path / "router"
    assert router.prepare(place)
    assert "Bash(agent-hub route:*)" in (place / ".claude/settings.json").read_text()
    (place / "AGENTS.md").write_text("mine")
    assert not router.prepare(place)
    assert (place / "AGENTS.md").read_text() == "mine"


def test_a_text_joins_a_task_one_time(hub, store, task, agterm):
    agterm["S1"] = {**agterm["S1"], "foreground": ["claude"]}
    question = ask(store, task)
    draft = store.add_draft("Also the CSV")
    text = {"task": task, "text": "Also the CSV", "draft": draft}
    assert place(hub, "add", text)[0] == 409 and store.task(task)["question"] == question
    store.register(replace(LEAD, conversation="conv-2"))  # after /clear
    answer = {"task": task, "question": question, "text": "Yes"}
    for do, order in (("answer", answer), ("add", text)):
        code, reply = place(hub, do, order)
        assert code == 409 and "cannot take messages" in json.loads(reply)["error"]
        store.answer(task, question, "Yes") if do == "answer" else store.register(LEAD)
    assert place(hub, "add", text)[0] == 200
    before = len(store.messages(task))
    assert place(hub, "add", text)[0] == 409  # from a second page
    assert len(store.messages(task)) == before and "Also the CSV" in store.messages(task)[-1]["text"]


def test_a_page_deletes_only_the_files_that_it_knew(hub, store, task, accounts, agterm):
    agterm["S1"] = {**agterm["S1"], "foreground": ["claude"]}
    old, new, extra = (files.keep(PNG) for _ in range(3))
    draft = store.add_draft("Fix", files=[old])
    save = {"draft": draft, "text": "Fix it", "seen": [old]}
    assert hub("POST", "/api/draft", {**save, "files": [old, new]})[0] == 200
    assert hub("POST", "/api/draft", {**save, "files": []})[0] == 200  # another page, opened before
    assert json.loads(store.draft(draft)["files"]) == [new]
    assert not (files.folder() / old).exists() and files.find(new)
    assert hub("POST", "/api/draft", {**save, "files": [old]})[0] == 200  # and one that still shows it
    assert json.loads(store.draft(draft)["files"]) == [new]
    order = {
        **save,
        "text": "Fix that",
        "files": [new],
        "seen": [new],
        "base": "Fix",
    }  # it has the first text
    assert hub("POST", "/api/draft", order)[0] == 200
    assert [row["text"] for row in store.drafts()] == ["Fix it", "Fix that"]
    store.edit_draft(draft, "Fix it", [new, extra], [new])
    assert place(hub, "add", {"task": task, "text": "Fix it", "files": [new], "draft": draft})[0] == 200
    assert json.loads(store.draft(draft)["files"]) == [extra]
    store.drop_draft(draft)
    assert store.add_draft("Next") != draft  # an old page must not find a new draft under this number
    [draft] = [row["id"] for row in store.drafts() if row["text"] == "Next"]
    assert hub("POST", "/api/draft", {"draft": draft, "text": "Next", "space": "work"})[0] == 200
    assert store.draft(draft)["space"] == "work"  # it goes to a private task now
    code, reply = hub("POST", "/api/draft", {**order, "text": "Late words", "space": "work", "files": []})
    assert code == 200 and json.loads(reply)["moved"]
    assert ("Late words", "work") in [(row["text"], row["space"]) for row in store.drafts()]


def test_a_shortcut_key_can_only_add(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(phone, "server", lambda: type("S", (), {"argv": []}))
    monkeypatch.setattr(phone, "policy", lambda _: {"authorizedkeysfile": [".ssh/authorized_keys"]})
    key = "ssh-ed25519 " + "A" * 60
    keys = tmp_path / ".ssh/authorized_keys"
    keys.parent.mkdir()
    keys.write_text("ssh-rsa OLD me")  # no line end
    phone.admit(f"{key} iphone\n", Path("/opt/hub/agent-hub"))
    assert keys.read_text().splitlines() == [
        "ssh-rsa OLD me",
        f'restrict,command="/opt/hub/agent-hub add" {key} agent-hub-iphone',
    ]
    for bad in (key, 'x",command="sh" ssh-ed25519 AAAA', "ssh-ed25519"):
        with pytest.raises(HubError):
            phone.admit(bad, Path("/opt/hub/agent-hub"))


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "evil.example:80"},
        {"Origin": "https://evil.example"},
        {"Origin": "http://localhost:3000"},
        {"Content_Type": "text/plain"},
    ],
    ids=["host", "origin", "other-local-app", "form-post"],
)
def test_other_sites_cannot_answer_for_the_user(hub, store, task, headers):
    question = ask(store, task)
    body = {"task": task, "question": question, "text": "Yes"}
    assert hub("POST", "/api/answer", body, **headers)[0] == 403
    assert store.task(task)["question"] == question
    if "Host" in headers:  # a name that points here must not read the tasks either
        assert hub("GET", "/api/state", **headers)[0] == 403
    assert hub("POST", "/api/answer", body)[0] == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example", "Content-Type": "text/plain"},
        {"Origin": "http://127.0.0.1", "Content-Type": "application/json"},
    ],
    ids=["other-site", "page"],
)
def test_the_rest_of_a_large_request_is_not_a_new_request(running, store, task, headers):
    host = f"127.0.0.1:{running.server_port}"
    body = json.dumps({"task": task, "text": "Merge it"})
    hidden = (
        f"POST /api/answer HTTP/1.1\r\nHost: {host}\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n\r\n{body}"
    ).encode()
    large = b"x" * (1 << 20) + hidden
    head = "".join(f"{name}: {value}\r\n" for name, value in headers.items())
    with socket.create_connection(("127.0.0.1", running.server_port), timeout=5) as link:
        link.sendall(
            f"POST /api/answer HTTP/1.1\r\nHost: {host}\r\n{head}Content-Length: {len(large)}\r\n\r\n".encode()
        )
        with suppress(OSError):  # the server can close before it reads all
            link.sendall(large)
            while link.recv(65536):
                pass
    assert not store.messages(task)


def test_the_page_answers_through_a_forwarded_port(hub, store, task):
    forwarded = {"Host": "localhost:50000", "Origin": "http://localhost:50000"}
    body = {"task": task, "question": ask(store, task), "text": "Yes"}
    assert hub("GET", "/api/state", **forwarded)[0] == 200
    assert hub("POST", "/api/answer", body, **forwarded)[0] == 200


def test_open_replaces_the_server_of_the_version_before_an_update(store, agterm, monkeypatch, tmp_path):
    def serve(version: str, port: int) -> Hub:
        monkeypatch.setattr("agent_hub.server.__version__", version)
        running = server(store, port)
        threading.Thread(target=running.serve_forever, args=(0.01,), daemon=True).start()
        return running

    now = serve("0.0.1", 0)
    port = now.server_port
    monkeypatch.setattr(cli, "URL", f"http://127.0.0.1:{port}/")
    monkeypatch.setattr("agent_hub.server.PAGE", tmp_path / "deleted")
    agterm["S5"] = {**node("S5", ""), "name": "agent-hub"}

    def ctl(*args):
        nonlocal now
        if args[:2] == ("session", "close"):
            now.shutdown()
            now.server_close()
            del agterm[args[-1]]
        elif args[:2] == ("session", "new"):
            assert {"--workspace-name=agent-hub", "--create-workspace"} <= set(args)
            now = serve(__version__, port)
            agterm["S6"] = {**node("S6", ""), "name": "agent-hub"}
        return "S6\n"

    monkeypatch.setattr(term, "ctl", ctl)
    for _ in range(2):  # the second time, the server is current and stays
        cli.open_hub()
        assert "S5" not in agterm and "S6" in agterm and cli.serving() == __version__
    now.shutdown()
    now.server_close()


def test_an_update_with_homebrew_keeps_the_installation(tmp_path):
    root, opt = HUB.parents[1], tmp_path / "brew/opt/agent-hub"
    env = {**os.environ, "HOME": str(tmp_path), "AGENT_HUB_CONFIG": str(tmp_path / "config.json")}
    for folder in (".claude", ".pi/agent"):
        (tmp_path / folder).mkdir(parents=True)

    def run(command: Path, *args: str) -> str:
        return subprocess.run(
            [sys.executable, command, *args], env=env, check=True, capture_output=True, text=True
        ).stdout

    def brew(version: str) -> None:
        keg = tmp_path / "brew/Cellar/agent-hub" / version
        for part in ("agent_hub", "bin", "pi", "skills"):
            shutil.copytree(root / part, keg / "libexec" / part)
        (keg / "libexec/agent_hub/__init__.py").write_text(f'__version__ = "{version}"\n')
        if opt.is_symlink():
            shutil.rmtree(opt.resolve())
            opt.unlink()
        opt.parent.mkdir(exist_ok=True)
        opt.symlink_to(keg)

    def serves(version: str) -> bool:
        for _ in range(100):
            try:
                link = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
                link.request("GET", "/api/version")
                if json.load(link.getresponse()) == {"agent-hub": version}:
                    return True
            except OSError:
                pass
            time.sleep(0.1)
        return False

    brew("1.0.0")
    run(opt / "libexec/bin/agent-hub", "install")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    command = [sys.executable, opt / "libexec/bin/agent-hub", "serve", "--port", str(port)]
    # Without agtermctl and gh the server reads nothing of the user.
    home = {"AGENT_HUB_HOME": str(tmp_path / "home"), "AGTERM_SESSION_ID": "", "AGTERMCTL": "/usr/bin/false"}
    running = subprocess.Popen(
        command, env={**env, **home}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        assert serves("1.0.0")
        brew("1.1.0")
        assert serves("1.1.0") and running.poll() is None  # the same process, so agterm keeps its session
    finally:
        running.kill()
        running.wait()
    links = [path for path in tmp_path.rglob("agent-hub") if path.is_symlink() and path != opt]
    assert len(links) == 4 and all(path.exists() for path in links)
    assert run(tmp_path / ".local/bin/agent-hub", "--version") == "1.1.0\n"
    assert "linked" not in run(tmp_path / ".local/bin/agent-hub", "install")


def test_install_keeps_the_settings_and_files_of_the_user(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    settings = tmp_path / ".claude/settings.json"
    settings.parent.mkdir()
    theirs = {"hooks": [{"type": "command", "command": "other"}]}
    settings.write_text(json.dumps({"model": "x", "hooks": {"Stop": [theirs]}}))
    settings.chmod(0o640)
    before = settings.read_text()

    install(HUB, Config())
    once = settings.read_text()
    install(HUB, Config())
    after = json.loads(once)
    assert settings.read_text() == once and once.count(json.dumps(COMMAND)) == 4
    assert after["model"] == "x" and after["hooks"]["Stop"][0] == theirs
    assert settings.stat().st_mode & 0o777 == 0o640
    assert [p.read_text() for p in settings.parent.glob("*.bak-*")] == [before]

    mine = tmp_path / ".local/bin/agent-hub"
    mine.unlink()
    mine.write_text("mine")
    with pytest.raises(HubError):
        install(HUB, Config())
    assert mine.read_text() == "mine"


def need(store, only_user="", times=1):
    for _ in range(times):
        store.need(LEAD, [brief.decision("Merge it?", "CI is green.", ["Yes (Recommended)"])], only_user)


def unread(store, task, waiter):
    need(store)
    store.answer(task, store.task(task)["question"], "Yes")
    store.db.execute("update message set at=at-120")
    store.listen("conv-1", waiter)


@pytest.mark.parametrize(
    "then, codes",
    [
        (lambda store, task: store.listen("conv-1", os.getpid()), []),
        (lambda store, task: store.listen("conv-1", 99999999), ["waiter.dead"]),
        # A turn that runs has no waiter: the one before it went.
        (lambda store, task: [store.listen("conv-1", 99999999), store.prompted("conv-1")], []),
        (lambda store, task: unread(store, task, os.getpid()), ["answer.stuck"]),
        (lambda store, task: need(store, "cost", 6), ["autopilot.held"]),
        # Marks without a reason are from a version before 0.2.1.
        (lambda store, task: [need(store, "cost", 6), store.db.execute("update message set guarded=1")], []),
        (
            lambda store, task: (Path.home() / ".claude/settings.json").write_text("{}"),
            ["hooks.claude", "install.images"],
        ),
        (lambda store, task: log.failed("server.error", KeyError("x")), ["error.internal"]),
        (lambda store, task: log.write("answer.notice", "draft", task=task), ["answer.notice"]),
        (lambda store, task: log.write("answer.typed", task=task, msg=9), []),
        # The user started a new conversation in the same terminal.
        (
            lambda store, task: [
                store.listen("conv-1", 99999999),
                store.register(Agent("claude", "S1", "P1", "conv-9")),
            ],
            [],
        ),
    ],
    ids=[
        "healthy",
        "dead-waiter",
        "busy",
        "answer-stays",
        "only-user",
        "old-marks",
        "no-hooks",
        "error",
        "notice",
        "new-answer",
        "new-conversation",
    ],
)
def test_doctor_prints_only_what_differs(store, task, agterm, monkeypatch, tmp_path, then, codes):
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.setattr(doctor, "MANAGED", tmp_path / "managed.json")
    (tmp_path / "user/.claude").mkdir(parents=True)
    (tmp_path / "user/.config/agterm").mkdir(parents=True)
    (tmp_path / "user/.config/agterm/hooks.conf").write_text("on status agent-hub on-status")
    install(HUB, Config())
    agterm["S1"] = runs("claude")
    then(store, task)
    store.db.execute("update task set updated=updated-120")
    report, differences = doctor.report(0, inside_server=True)
    assert [line.split()[1] for line in report.splitlines() if line.startswith("✗")] == codes
    assert differences == len(codes)
    assert "Fix sign-in" not in report and "Merge it" not in report


@pytest.mark.parametrize(
    "rules, opens, added",
    [
        ("allowtcpforwarding yes\npermitopen any", True, ""),
        # The key of the phone allows each port, but the server closes all of them.
        (
            "disableforwarding yes\nallowtcpforwarding yes\npermitopen any",
            False,
            "AllowTcpForwarding local PermitOpen localhost:* 127.0.0.1:* [::1]:* AllowStreamLocalForwarding no",
        ),
        # One port is not sufficient: the hub and other pages can use a different one.
        (
            "allowtcpforwarding local\npermitopen 127.0.0.1:7431",
            False,
            "PermitOpen localhost:* 127.0.0.1:* [::1]:*",
        ),
        (
            "allowtcpforwarding remote\npermitopen db.lan:5432",
            False,
            "AllowTcpForwarding yes PermitOpen localhost:* 127.0.0.1:* [::1]:* db.lan:5432",
        ),
    ],
    ids=["default", "closed", "one-port", "keeps-others"],
)
def test_the_phone_gets_each_localhost_port_and_nothing_more(rules, opens, added):
    rules = {name: values.split() for name, _, values in (line.partition(" ") for line in rules.splitlines())}
    assert phone.opens(rules) is opens
    if added:
        assert added in " ".join(phone.block(rules).split())
        assert "PermitOpen any" not in phone.block(rules)


@pytest.mark.parametrize(
    "then, end",
    [
        (lambda store, task: log.write("answer.typed", task=task, msg=2), "ends at typed: no turn followed"),
        # The hook of an older version types the answer and writes no line.
        (lambda store, task: log.write("turn.started", "hub", task=task), "complete"),
        (lambda store, task: log.write("turn.started", "user", task=task), "ends at claimed: not typed"),
    ],
    ids=["no-turn", "old-hook", "typed-by-the-user"],
)
def test_trace_names_the_step_where_an_answer_stops(store, task, monkeypatch, then, end):
    need(store)
    time.sleep(0.002)  # the log rounds to 1 ms: a question in the same one looks like a turn after the answer
    store.listen("conv-1", 10)
    store.answer(task, store.task(task)["question"], "Yes")
    monkeypatch.setattr(os, "getpid", lambda: 99999999)  # the hook that took it is gone
    store.claim("conv-1", 10)
    then(store, task)
    now = time.time() + 300
    assert trace.Trace(store, task, log.read(), now).ways()[-1].endswith(f"→ {end}")


def test_trace_says_when_the_agent_went_on_with_another_task(store, task):
    store.finish(LEAD, "Done", True)
    store.answer(task, None, "One more thing")
    store.dismiss(task, True)
    second = store.start(LEAD, "Next", "/work/app", [])
    assert f"ends at answered: its conversation went on with task {second}" in trace.report(task)


def test_the_log_never_stops_the_hub_and_forgets_old_days(store, task, tmp_path):
    folder = tmp_path / "home/log"
    today = next(folder.glob("*.jsonl"))
    today.write_text('{"at": 1, "what": "cut')
    assert log.read() == []
    old = folder / "2000-01-01.jsonl"
    old.write_text("")
    os.utime(old, (0, 0))
    today.unlink()
    for _ in range(3):
        log.failed("server.error", KeyError("a title"))
    assert not old.exists()
    assert [line["what"] for line in log.read()] == ["server.error"]  # a loop writes one line, not three
    shutil.rmtree(folder)
    folder.write_text("a file, so that no log can be written")
    need(store)
    assert store.task(task)["state"] == "asking"


def test_something_is_wrong_gives_the_data_of_the_hub_and_no_text_of_the_task(
    hub, store, task, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    need(store)
    status, body = hub("POST", "/api/report", {"task": task, "expected": "The button\nstarts a test"})
    found = json.loads(body)
    assert (status, found["goal"]) == (200, "The button starts a test")
    for part in (
        "The button starts a test",
        f"agent-hub trace {task}",
        "agent-hub doctor",
        "it waits for you",
    ):
        assert part in found["text"]
    assert "Fix sign-in" not in found["text"] and "Merge it" not in found["text"]
    # The page can say only codes: a message of an error can have the text of a task.
    hub("POST", "/api/log", {"what": "page.error", "name": "Fix sign-in", "where": "/work/app"})
    assert "Fix sign-in" not in logged(tmp_path) and "/work/app" not in logged(tmp_path)
    assert log.read()[-1]["why"] == "Error"
