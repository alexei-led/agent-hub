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
  quiet --> working: you write
  waiting --> working: stage
  working --> done: finish --good
  working --> failed: finish --bad
```

When a turn ends without a reason, the hub first asks the agent one time. Then it shows you the last words of the agent.

On the page, you can end a task from each state: "Drop task" makes it `failed`, "Mark as done" makes it `done`.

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
  Note over Agent: The hook gives task 12<br/>to the first agent in this session
  Server-->>Agent: Your text, or "read task 12"
```

If the worktree of a continued task is gone, the session starts in the main checkout.

## Data

```mermaid
erDiagram
  TASK ||--o{ MESSAGE : has
  TASK ||--o{ CHANGE : "has, for the strip"
  TASK ||--o{ PLACE : "left work in"
  PANE ||--o| TASK : "shows, by conversation"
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

| File                    | Function                                                                  |
| ----------------------- | ------------------------------------------------------------------------- |
| `store.py`              | Tasks, messages, and all rules about states                               |
| `brief.py`              | Reads the Markdown of a question. Refuses a question that has no context. |
| `config.py`             | Accounts, spaces and launch commands from `config.json`                   |
| `hooks.py`              | The code in the hooks of Claude Code, Pi and agterm                       |
| `server.py`, `page/`    | The page and its API                                                      |
| `term.py`               | All calls to `agtermctl`, and the question on a screen                    |
| `cli.py`, `install.py`  | Commands and installation                                                 |
| `log.py`                | The log for diagnosis                                                     |
| `trace.py`, `doctor.py` | Reports from the log and the database. They only read.                    |
| `pi/index.ts`           | The Pi extension                                                          |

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

| Failure                                        | Result                                                                                                                                                                                                                       |
| ---------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| agterm has no events                           | The server reads the tree each 1.5 seconds.                                                                                                                                                                                  |
| The server stops                               | Agents can report. The page shows an error. `agent-hub open` starts the server again.                                                                                                                                        |
| An update deletes the files of the old version | All links go through the `opt` folder of Homebrew, thus to the new version. The server examines this link every 2 seconds. If the version is different, it starts the new one in the same process, and the page loads again. |
| The hook stops                                 | The answer stays in the database. The hook of the next turn gives it to the agent.                                                                                                                                           |
| The session closes                             | The task moves to "Needs you". You can continue it.                                                                                                                                                                          |
| agterm does not answer                         | The page shows the error and the last known sessions.                                                                                                                                                                        |
| `gh` is missing, or cannot read a repository   | There is no hint from its pull requests.                                                                                                                                                                                     |
| `config.json` has an error                     | The page shows the error. Agents do not get your answers until you correct the file.                                                                                                                                         |

## Security limits

- The server listens only on `127.0.0.1` and accepts requests only from its own page. agterm can show that page on an iPhone or a second Mac through its SSH connection. The port there is different, thus the server does not examine the port.
- A program that operates as you can write to the database. The hub cannot prevent this. Claude Code then gets a false answer as your input. Such a program can also type in your terminals without the hub.
- Your answer on the page is an approval of what the question says. If you turn on autopilot for a task, its answers are approvals too. Permission prompts stay in the terminal.
- The hub types only what you wrote, the question that you answered, and the number of the task. It does not type the text of other tasks.
- The log and the reports have no text. A kept screen has the text of a terminal; the hub keeps none for a `private` account.
- `private` stops `agent-hub` commands from showing work tasks to a personal agent. It does not stop an agent that opens the database file.
