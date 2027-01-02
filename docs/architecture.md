# Architecture

For a person who changes the code. The [user guide](guide.md) shows how to use the hub.

## Parts

```mermaid
flowchart LR
  you([You])
  page[Page<br/>in agterm]:::core
  server[Server<br/>127.0.0.1:7431]:::core
  db[(hub.db<br/>SQLite)]:::store
  hook[Hook or<br/>Pi extension]:::core
  agent[Lead agent<br/>Claude Code or Pi]:::ext
  term[agterm]:::ext

  you <--> page <--> server <--> db
  agent -->|agent-hub<br/>commands| db
  db -->|answers| hook -->|new turn| agent
  term -->|session status| server
  server -->|new session| term

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef ext   fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
  classDef store fill:#fff7ed,stroke:#ea580c,color:#431407
```

Green is agent-hub. Blue is a different program. Orange is storage.

The database is the only connection between the parts. You can stop and start each part, and no message is lost.

## An answer goes to the agent

```mermaid
sequenceDiagram
  participant Agent
  participant Hook
  participant DB as hub.db
  participant Page
  Agent->>DB: agent-hub need: a brief with decisions
  Note over Agent: The turn ends
  Hook->>DB: Is there a message? (2 times each second)
  DB-->>Page: Goal, context, answers, recommendation
  Page->>DB: All answers, for this brief
  DB-->>Hook: Answers
  Hook->>Agent: Types them in the terminal
  Note over Agent: A new turn starts
```

The page sends the number of the brief with the answers. If the agent sent a new brief, the server refuses the old answers.

Claude Code tells the agent that a text from a hook is not from the user, thus not an approval. For this reason the hook types your answer into the terminal of the agent. First it types one character. If this character does not show alone, the input has a draft or is not ready. Then the hook deletes the character and ends with exit code 2: `asyncRewake` starts the turn, but the agent can ask you again before a merge or a deletion.

The hook also types an answer of autopilot. This text starts with "Autopilot", so the agent and the transcript show who decided. The reminder about a turn without a reason is not from you, and the hook never types it. In Pi, the extension sends the answer as a user message.

A question closes when you type in the terminal of its agent. The hook gets the same input for a prompt that you typed, a scheduled prompt and a prompt of a plugin. Thus, if a question is open, the hook waits up to 3 seconds for the entry in the transcript, which has the origin of the prompt. If it does not find the entry, it takes the prompt as yours.

## A task writes to a task

```mermaid
flowchart TD
  tell[agent-hub tell] --> check{Same privacy? Both open? Fewer than 10 messages?}
  check -->|no| refuse[The command says why]
  check -->|yes| db[(letter)]
  db --> how{What does the other agent do?}
  how -->|works| report[Reads it in the output of its next command, or at the end of the turn]
  how -->|waits for this task| wake[The hook starts its turn]
  how -->|waits for something else| later[Reads it in its next turn]
```

The hook gives these texts with exit code 2 and never types them, because typed text counts as text of the user. Each line of another agent starts with `>`, so it cannot look like a line of the hub. The table `waits` holds which task waits for which. The hub refuses a circle.

## A task hears of the other tasks

```mermaid
flowchart TD
  report[start, resume, stage, plan or name] --> open[Other open tasks that are not in heard]
  open --> check{May the two talk? Does the session run?}
  check -->|yes| say[The command prints number, title and folder] --> db[(heard)]
  check -->|no, or agterm does not answer| later[Examined again at the next report]
```

The hub does not push this and wakes no agent. A task that another session continues hears of all again.

## A session that already runs gets a task

The page lists each agterm session with Claude Code or Pi in its main pane that has no task and no parent session. The page types your answer to such a session. "Track this session" types one request, in the same way as an answer. The agent then runs `agent-hub start`, because only the agent knows its work. The hub does not write the task itself.

To find a question in such a session, the hub reads its screen every 15 seconds while the agent is idle. It looks for a status line whose next step is ❓, or for a question at the end of an answer.

## States of a task

```mermaid
stateDiagram-v2
  [*] --> working: start
  working --> asking: need
  working --> waiting: wait
  working --> quiet: the turn ends<br/>two times without a reason
  asking --> working: you answer
  quiet --> working: you write,<br/>or a new agent continues
  working --> quiet: error of the provider
  waiting --> working: stage
  working --> done: finish --good
  working --> failed: finish --bad
```

When a turn ends without a reason, the hub first asks the agent one time. Then it shows you the last words of the agent.

### An error of the provider

```mermaid
sequenceDiagram
  participant Agent
  participant Hook
  participant DB as hub.db
  participant Server
  Agent->>Hook: StopFailure, or agent_settled with an error in Pi
  Hook->>DB: fault: limit, signin or provider
  DB-->>Server: The task needs you
  alt You select an agent
    Server->>Server: Closes the old session
    Server->>DB: continued, with the new agent, account and profile
  else You select "Wait"
    Server->>DB: fault.again: the time
    Server->>DB: At this time: a message to the same agent
  end
```

A `fault` ends when the state of its task changes. An error that comes again in 5 minutes is the same fault. If the agent has an open question, the question stays and there is no fault: the answer starts a turn, and that turn shows the error again. `usage.py` finds the kind of error and the end of the limit in the text, because Claude Code and the providers have no common code for them.

On the page, you can end a task from each state: "Drop task" makes it `failed`, "Mark as done" makes it `done`. "Undo" after "Drop" on a row gives the task its state, question and note back, as long as nothing else happened to it.

The hub does not end a task, because a wrong guess would hide work. It calculates the hint "Looks finished" for an open task when the agent does not work and asks nothing, and one of these is true:

- All pull requests in its links are merged, and its plan has no open step.
- All steps of its plan are done, and its session is closed.

Each `agent-hub` command of the agent records the folder and the branch in which it runs. For a result, a thread of the server reads git at these places and never writes. After a squash merge, git says that the commits are not merged. The state of the pull request is then the correct one.

## A session starts

A new task and a continued task use the same path. The text waits in the database, so no launcher has to accept a prompt.

```mermaid
sequenceDiagram
  participant Page
  participant Server
  participant agterm
  participant Agent as New agent
  Page->>Server: Start or continue task 12
  Note over Server: Finds the launch command for<br/>agent, account and router profile
  Server->>agterm: New session, same folder and workspace
  agterm->>Agent: Starts
  Note over Agent: The hook gives task 12<br/>to the first agent of its<br/>kind and account in this session
  Server-->>Agent: Your text, or "read task 12"
  Agent->>agterm: agent-hub name: a short name for the session
```

The agent can start before the server saves the task. The hook then waits up to 40 seconds for it. An agent of a different account or kind does not get the task.

The server opens the session with a name from simple rules, because a new agent needs time to start. The name is only in agterm, not in the database: a continued task gets a new name. No session of a task gets the name `agent-hub`, because `agent-hub open` finds the hub by that name.

For a team, the text of the lead has the rules for its workers and, if you selected an agent for them, its launch command. The server examines this agent as it examines the lead: it must be in `config.json`, and a private repository takes only agents of its account.

The search for similar tasks is the same for a draft on the page (`/api/similar`) and for the agent of a new task. The page shows all tasks, but an agent gets only those that its account can read.

If the worktree of a continued task is gone, the session starts in the main checkout.

## A file and a voice note

```mermaid
flowchart LR
  page[Page]:::ext -->|POST /api/file| files[files.py<br/>type from the content]:::core
  phone[iPhone shortcut]:::ext -->|SSH, stdin| add[agent-hub add]:::core --> files
  files --> folder[(files/<br/>random names)]:::store
  files -->|a sound| voice[voice.py]:::core -->|starts| engine[voice.mjs<br/>tinyasr in Node.js]:::ext
  folder -->|path in the text| agent[Agent]:::ext

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef ext   fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
  classDef store fill:#fff7ed,stroke:#ea580c,color:#431407
```

The database has only the names of the files, in the draft. An agent gets the path in the text and opens the file itself, thus this is the same for Claude Code and Pi. The models do not read sound, so an agent gets only the text of a voice note.

agterm gives its pages no pasted files, no file dialog and no microphone. For this reason, the server reads the clipboard when you push the button, and the iPhone uses a shortcut. The server also records: macOS gives the microphone to agterm for the programs that run in it.

```mermaid
sequenceDiagram
  participant Page
  participant Server
  participant Mic as osascript
  participant Claude as claude -p
  Page->>Server: listen
  Server->>Mic: Starts it with a new file
  loop 10 times each second
    Page->>Server: level
  end
  Page->>Server: heard
  Server->>Mic: Makes the stop file
  Server->>Server: Makes a draft with the sound, then the text
  Server-->>Page: Text as spoken
  Page->>Server: correct
  Server->>Claude: Text, names of the repositories
  Claude-->>Page: Corrected text
```

A recording ends after 5 minutes, and the page then asks for its text. If no page asks for the level for 60 seconds, the hub ends the recording. Each recording is a draft before it becomes text. The page deletes this draft when the text is safe in a different place, thus nothing is lost if the page closes. The draft of an answer has the private account of its task or of the folder of its session. Without one, it has the account of the agent. The draft of a text from the bottom of the page has the private account of its repository, its task, its draft or the view, as it was when the recording started. An update of the hub waits until the draft has its text. Claude runs without tools, settings and history. `agent-hub open` turns on `--file-drops` of agterm.

The models of tinyasr are not in the package. `agent-hub voice --install` downloads them from one commit and compares their SHA-256. The hub operates without them.

## The router

```mermaid
sequenceDiagram
  participant Page
  participant Server
  participant Router as Router session
  participant DB as hub.db
  Page->>Server: Find the places for this text
  Server->>DB: Input 41, with the text, for this session
  Server->>Router: Types: [agent-hub] Input 41 …
  Router->>DB: agent-hub route 41 - (parts on stdin)
  Note over DB: Each part must be an exact quote
  DB-->>Page: Parts, what is left out, an answer
  Note over Page: You correct the places and push "Send"
  Page->>Server: The parts
  Server->>DB: outbox: due in 10 seconds
  opt You push "Undo"
    Server->>DB: The text becomes a draft, the row goes
    Page->>DB: Takes the text and deletes the draft
  end
  Server->>Server: Starts tasks, adds texts, answers
```

The hub finds the router by the context of its agterm session, because agterm keeps it after a restart and a name can change. Only the session that got the input can answer it. It can answer again until you send the text, and the page then shows the new proposal. An answer changes nothing but the proposal on the page.

If the router works, has a draft or is closed, the server types nothing and says so.

The page can close after "Send": a thread of the server empties the outbox. It writes down each part before it sends it. A part that cannot go to its place becomes a draft. After a stop in the middle of a part, that part also becomes a draft, because the hub cannot know if the agent got it.

"Undo" makes the draft in the same transaction, thus the text is safe if the page does not get the reply. If the reply to "Send" does not come, the page sends the text again with the same `ticket`, and the hub does not add it a second time.

An answer to a question with `--only-user`, or to more than one question, does not go through the outbox. You must open the task. Autopilot does not answer a question while its answer is in the outbox or while the router reads a text. If the router says that a text is for the task, or if the answer cannot go, autopilot is off for the task.

### Whose work a text is

`reserved()` in `server.py` finds the private accounts of a text. The server examines this when the text goes in the outbox, and again when it goes out:

| Field | Meaning |
|---|---|
| `project`, `also` | The repositories of a new task |
| `named` | The repositories that the words name |
| `space` | The private account of a task or repository that the user selected, or of the full text |
| `draft` | The draft from which the text comes. It has its own `space` |

The page keeps the account as `owner` of each phrase. Each phrase counts by its own words and its place. A phrase that names no repository and gets no place belongs to the account of the full text. Undo, a draft and "Back to one text" keep the account that the user selected, until the user selects a different place.

## Data

```mermaid
erDiagram
  TASK ||--o{ MESSAGE : has
  TASK ||--o{ CHANGE : "has, for the strip"
  TASK ||--o{ PLACE : "left work in"
  PANE ||--o| TASK : "shows, by conversation"
  TASK ||--o{ LETTER : "sends and gets"
  TASK ||--o| WAITS : "waits for a task"
  TASK ||--o{ HEARD : "heard of"
  TASK ||--o{ FAULT : "stopped at"
  TASK ||--o{ TURN : "used, by day, agent and model"
  DRAFT {
    text text "until the user starts it"
    text author "an agent, or empty for the user"
    json files "names in the folder files"
  }
  INPUT {
    text session "of the router"
    json parts "quotes and places"
    text reply "for the user"
    real answered
  }
  VERDICT {
    text said "the place that the router found"
    text chosen "the place that the user selected"
  }
  OUTBOX {
    real due
    json body "the full text, the parts, and which of them went out"
  }
  TASK {
    int id
    text goal "for a user who forgot the task"
    text space "personal or work"
    text state
    text conversation "the agent"
    text account
    text router
    int question "message with the open brief"
    real autopilot "start time, or 0"
  }
  CHANGE {
    real at
    text state
  }
  MESSAGE {
    text author "agent, user or hub"
    text kind
    json decisions "question, context, answers"
    real delivered "empty: not read"
  }
  LETTER {
    int sender "the task that writes"
    text text
    real delivered "empty: not read"
  }
  WAITS {
    int other "wakes the task when it ends or writes"
  }
  HEARD {
    int other "a task that the agent heard of"
  }
  FAULT {
    text why "limit, signin or provider"
    text agent "with account and router, as it was"
    real ended "empty: the task stands there now"
    real again "the user waits until then"
  }
  TURN {
    text day
    int output "tokens"
    real cost "only from Pi"
  }
  PLACE {
    text folder
    text branch
  }
  PANE {
    text pane "address in agterm"
    text conversation
  }
```

The server examines the open questions every 1.5 seconds and does the work of autopilot. The page can be closed.

The table `words` is a full-text index (SQLite FTS5) with one row for each task. The store writes it with each message.

The table `reading` holds how far the hub read each transcript. The hook of Claude Code reads only the new part, also of the subagents. Pi reports its messages itself.

There is one database. `space` divides the tasks into personal and work tasks.

## A change goes to the page

```mermaid
flowchart LR
  agent[Agent or hook]:::ext -->|writes| db[(hub.db)]:::store
  term[agterm]:::ext -->|events| server[Server]:::core
  db -->|data_version,<br/>each 0.05 s| server
  server -->|new state| stream[/api/events]:::core
  stream --> page[Page]:::core
  page -->|GET /api/state| server

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef ext   fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
  classDef store fill:#fff7ed,stroke:#ea580c,color:#431407
```

The server builds the state one time for each change, and all pages get the same copy. A request does not wait for agterm: the server reads the tree and the screens in the background. The state has only the messages that the list shows. The page gets all messages of the open task from `/api/tasks`.

The stream says only that the state changed. It sends a ping each 3 seconds. If the page has no stream, it asks each 1.5 seconds. A hidden page asks nothing.

## Modules

| File | Function |
|---|---|
| `store.py` | Tasks, messages, and all rules about states |
| `brief.py` | Reads the Markdown of a question. Refuses a question that has no context. |
| `config.py` | Accounts, spaces and launch commands from `config.json` |
| `hooks.py` | The code in the hooks of Claude Code, Pi and agterm |
| `server.py`, `page/` | The page and its API |
| `usage.py` | Errors of the providers, tokens, and the numbers of a week |
| `files.py` | Images and sounds: types, storage, clipboard |
| `microphone.py` | Records on this Mac |
| `voice.py`, `voice.mjs` | Speech to text, and its correction by Claude |
| `router.py` | The session and the folder of the router, and its input |
| `term.py` | All calls to `agtermctl`, and the question on a screen |
| `cli.py`, `install.py` | Commands and installation |
| `log.py`                | The log for diagnosis                                                     |
| `trace.py`, `doctor.py` | Reports from the log and the database. They only read.                    |
| `phone.py` | Examines and corrects the SSH server that a paired iPhone uses, and lets a shortcut in |
| `pi/index.ts` | The Pi extension |

## The log

```mermaid
flowchart LR
  server[Server]:::core --> log[(log/DATE.jsonl)]:::store
  cli[Commands<br/>and hooks]:::core --> log
  pi[Pi extension]:::core --> log
  page[Page]:::core -->|/api/log| server
  log --> trace[trace and doctor]:::core
  db[(hub.db)]:::store --> trace
  trace --> report[Something is wrong]:::core --> agent[Agent]:::ext

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef ext   fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
  classDef store fill:#fff7ed,stroke:#ea580c,color:#431407
```

The log is in files, not in a table: each write to the database makes the server build its state again, and the log must work when the database does not.

One line is one event: `at`, `v`, `by`, `pid`, `what`, and if they apply `why` (a code), `task`, `q` (the message with the question), `msg`, `session` and numbers. `log.py` drops a value that is not a number or a code, so text and paths do not get in. A write that fails is silent: the log must not stop the hub.

The store writes its events after the commit, so a change that was rolled back is not in the log. A loop writes the same fault at most one time each minute.

## Failures

| Failure | Result |
|---|---|
| agterm has no events | The server reads the tree each 1.5 seconds. |
| The server stops | Agents can report. The page shows an error. `agent-hub open` starts the server again. |
| An update deletes the files of the old version | All links go through the `opt` folder of Homebrew, thus to the new version. The server examines this link every 2 seconds. If the version is different, it starts the new one in the same process, and the page loads again. |
| The hook stops | The answer stays in the database. The hook of the next turn gives it to the agent. |
| The provider refuses the agent | The task moves to "Needs you" with the error. You select who continues. |
| The agent writes nothing for 20 minutes | The page says so. The server looks at the time of the transcript. |
| The new agent cannot start | The task is in "Session closed", or its card says why. All that was said stays. |
| The session closes | The task moves to "Session closed". You can continue or drop it. An open question stays in "Needs you". |
| The new session has an agent of a different account | The agent does not get the task, and the page says why. |
| The server cannot save a new task | It closes the new session. |
| A text cannot go to its place | It becomes a draft, and the page says why. The other texts go out. |
| Two pages change the same draft | The page sends the text that it opened. If the hub has a newer one, it keeps both. |
| agterm does not answer | The page shows the error and the last known sessions. |
| `gh` is missing, or cannot read a repository | There is no hint from its pull requests. |
| `config.json` has an error | The page shows the error. Agents do not get your answers until you correct the file. |

## Security limits

- The server listens only on `127.0.0.1` and accepts requests only from its own page. agterm can show that page on an iPhone or a second Mac through its SSH connection. The port there is different, thus the server does not examine the port. `agent-hub phone --allow` lets the SSH server forward only to the ports of this Mac.
- A program that operates as you can write to the database. The hub cannot prevent this. Claude Code then gets a false answer as your input. Such a program can also type in your terminals without the hub.
- The server takes a file only from its page, and finds the type in the content. It gives back only files with its own random names. Another site cannot show them.
- Only a page on the port of the hub can start the microphone, thus not one that came through SSH. macOS shows its sign while the microphone is on.
- The key of an iPhone shortcut has `restrict` and one fixed command in `authorized_keys`. A person with this key can put drafts on your page, but cannot start one.
- The router reads your texts, thus it can propose the wrong place. It cannot send, start or approve: only your button does. The task gets your words. The hub adds only the phrase that is "For all the others".
- Your answer on the page is an approval of what the question says. If you turn on autopilot for a task, its answers are approvals too. Permission prompts stay in the terminal.
- The hub types only what you wrote, the question that you answered, the number of the task, and fixed requests to the agent. It does not type the text of other tasks.
- The log and the reports have no text. A kept screen has the text of a terminal; the hub keeps none for a `private` account.
- `private` stops `agent-hub` commands from showing work tasks to a personal agent. It does not stop an agent that opens the database file.
