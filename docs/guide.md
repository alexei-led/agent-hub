# User guide

Install agent-hub [as the README shows](../README.md#install).

## Page

![One text goes to a task, to a new task and to a question. The list and the open task stay in sight](page-light.png)

The left side is the list of tasks. The right side is one task, with all that you must know to decide:

1. The goal of the task, for the time when you do not remember it
2. The decisions, each with a context, the answers and a recommendation
3. The work since your last answer, the plan, the links and the time

After your answer, the next task that waits for you opens. "Undo" brings you back to the answer. After all other actions, the page stays on the task. The Back button of the browser goes to the task that you saw before. On a phone, the list and the task are two screens.

The list shows what waits for you first:

| Part of the list | Contents |
|---|---|
| Needs you | Agents that are [out of limit](#an-agent-is-out-of-limit), questions and stops. The longest wait is first. This part is always open |
| Results to read | [Finished tasks](#the-end-of-a-task) that you did not move to Done |
| Session closed | [Tasks whose session closed](#a-closed-session) before the end |
| Autopilot decided | Questions that [autopilot](#autopilot) answered in the last hour |
| At work | Tasks that continue without you, by agterm workspace |
| Waiting | Tasks that wait for a check, a review or another task |
| Drafts | [Texts that you did not send](#drafts), and texts that agents or your iPhone left for you |
| No task | Claude Code and Pi sessions [without a task](#sessions-without-a-task) |

Push the name of a part to open or close it. "Autopilot decided", "Waiting" and "No task" are closed at first. The page remembers what you select.

The colored word in each row says what the task is: a decision, a permission, a stop, a result. Orange means that you must act. Red means that the agent cannot continue.

In the time strip, blue is work, orange is the wait for you now, gray is a wait for you before, stripes are a wait for someone else, red is a stop by the provider.

| Key | Action |
|---|---|
| `1` to `9` | Select this answer |
| `Enter` | Send the answers, then go to the next task that needs you |
| `u` | Undo a text, an answer or a drop |
| `r` `e` | Write to the agent, or ask for a simpler question |
| `j` `k` | Go to the next or previous task |
| `a` | Start or stop autopilot for this task |
| `s` | [Replace the agent](#replace-the-agent) |
| `o` | Show the terminal |
| `/` | Find a task |
| `n` | Write work, an answer or a question |
| `m` | Speak it |
| `d` | Show finished tasks |
| `w` | Show [the numbers of the week](#numbers) |
| `?` | Show all keys |

You can undo an answer for 3 seconds.

You can also type an answer. `1, but keep it small` selects the first answer and adds your words. The line below the field shows what goes out. If a question has some decisions, one more field adds words to all the answers.

To speak a text, push [the microphone](#speak).

### The page on an iPhone

The same page operates in the agterm application on an iPhone.

```mermaid
flowchart LR
  phone[agterm on the iPhone<br/>127.0.0.1, a free port]:::ext
  tail[Tailscale<br/>port 22]:::ext
  ssh[SSH server<br/>of the Mac]:::ext
  hub[Hub<br/>127.0.0.1:7431]:::core

  phone --> tail --> ssh --> hub

  classDef core fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef ext  fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
```

1. Pair the iPhone in agterm: Settings, Phones, Add Phone. This needs an SSH server on the Mac, usually Remote Login.
2. On the Mac, type `agent-hub phone`. It finds the SSH server that the iPhone uses, also behind `tailscale serve`, and says if the iPhone can open the page. It changes nothing.
3. If it cannot, type `agent-hub phone --allow` in a terminal. This needs your password, because it changes the settings of the SSH server.
4. Close agterm on the iPhone and open it again. Then open the session `agent-hub`.

The iPhone shows an address with `127.0.0.1` and a number that is not 7431. This is correct: agterm listens there and sends the page through SSH.

"Show terminal" selects the session on the Mac. agterm on the iPhone does not follow. The page then says which session to open: go back to the list of agterm and tap its name.

`--allow` puts some lines at the top of the settings file of that server:

- The SSH server can then forward to each port of `localhost`, `127.0.0.1` and `::1` on this Mac. Thus a hub on a different port and other localhost pages in agterm operate too.
- It does not open other computers. If all forwarding was off, the other types stay off.
- The old file stays next to the new one, with the date in its name. To go back, copy it over the new one and restart the SSH server.
- Each key that can log in through this server gets the same right, if the key has no limit of its own.

Do not give the hub a Tailscale address with `tailscale serve` or `tailscale funnel`. The hub has no password and can type in your terminals. It refuses such requests.

## Say or write anything

```mermaid
flowchart LR
  text[You speak or write<br/>all in one text]:::up --> router[The router finds the place<br/>of each phrase]:::ext --> check[You look at the places<br/>and correct them]:::up
  check -->|Send| old[A task that exists,<br/>or its question]:::core
  check -->|Send| new[A new task]:::core
  router -->|a question about tasks| answer[Its answer]:::core

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef ext   fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
  classDef up    fill:#fef3c7,stroke:#d97706,color:#451a03
```

The line at the bottom of the page takes all: work, an answer to an agent, a question about your tasks. Push it, or the key `n` to write and `m` to speak. The list and the task stay in sight.

1. Speak, or write and push "Next". You can say some things in one text.
2. [The router](#the-router) shows each phrase with its place. The tasks that get something have a blue border in the list. Push a place to select a different one. You can also correct the words of a phrase, or say a correction.
3. Push "Send", or `Cmd+Enter`. The button says to how many places the text goes. For 10 seconds, "Undo" or the key `u` brings all of it back.

- **For all the others** is an order such as "do not touch dotfiles". The hub adds it to each of the other phrases.
- **Not sent** is a phrase that the router left out. Push it to select a place. Short words such as "listen" stand after "Left out" and do not go out. "Back to one text" brings all your words back.
- **Where does it go?** The router is not sure. Push one of its two places, or select a different one.
- **An answer** goes to the open question of a task. It turns [autopilot](#autopilot) off for this task. If the session of the task is closed, the hub starts it again.
- **Open the task and answer** shows when an answer needs a look at its question: the agent marked it as impossible to undo, or it asks more than one thing. The button puts your words there, and you send them there.
- **A question to the router** gets its answer above your text. "Done" clears both. Or change the text and push "Next".
- **The question of this task changed** shows when an agent asks something new while you look. The hub sends nothing there until you push "Send it there anyway".
- **Later**, or `Esc`, closes the text and keeps it, also while the router reads. The line then shows it with an orange dot.

The page can close after "Send". If a text cannot go to its place, the page says why and the text is in "Drafts". An answer that cannot go also turns autopilot off, so that it does not answer in your place.

"Undo" puts the text back in the line. If you write the next one already, or if you push "Undo" on a different page for the text of a private account, the text is in "Drafts".

Without the router, the text is one piece, and you select its place. The page shows a maximum of three open or finished tasks with similar words. "Send it there" selects one.

### A new task

The page reads the text and fills the settings of a new task. "Change" shows them. A setting that you changed is bold.

| Field | How the page fills it |
|---|---|
| One agent or a team | A team, if the text contains "team" |
| Repository | The first repository that you name, or the last one that you used |
| More repositories | The other repositories that you name |
| Agent | The agent that you used last for this account. For a private repository, only agents of its account |
| Workers | Only for a team: the agent of the workers. If you select none, the lead decides. For a private repository, only agents of its account |
| agterm workspace | The workspace of the repository, also for a team. agterm creates a workspace that does not exist |

The session gets a short name from the English words of your text, or from the name of the repository. Then the agent gives it a better one of 2 to 4 English words. The title of the task does not change.

`agent-hub new 'Fix the export'` puts a draft on the page from a terminal, a script or an agent. `agent-hub new -` reads the text from stdin. Nothing starts until you push "Start".

### Drafts

"Drafts" in the list shows the texts that wait for you, and also which agent wrote one. Push a draft to read, correct and send it. "Delete" removes it.

The page saves your changes when you close the draft, and keeps them if it loads again before that. If you change one draft on two pages, the hub keeps both texts.

### Images and voice notes

```mermaid
flowchart LR
  image[Image]:::ext --> hub[Your text]:::core
  sound[Voice note]:::ext --> words[Speech to text<br/>on this Mac]:::core --> hub
  hub -->|you correct the text<br/>and push Start or Send| agent[The agent gets the text<br/>and opens the images]:::core

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef ext   fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
```

To add an image or a sound to your text, do one of these:

- Drag the file to the page. This operates on the Mac.
- Push "Paste from the Mac", or `Cmd+V`. The hub reads one image from the clipboard of the Mac, and only at that moment.
- Send it [from the iPhone](#voice-notes-and-images-from-an-iphone).
- Type `agent-hub new 'Fix this page' --file screen.png`.

The hub knows PNG, JPEG, GIF, WebP and HEIC images, and M4A, WAV, MP3, CAF and AIFF sounds, up to 25 MB. It changes HEIC to JPEG. The files are in `~/.local/state/agent-hub/files`, and only your user can read them. A file that is older than 90 days goes when you add a new one.

Claude Code can open the images because `agent-hub install` permits it to read this folder, and only this one.

### Speak

```mermaid
flowchart LR
  push[Push the microphone,<br/>speak, push again]:::up --> said[Text as spoken,<br/>made on this Mac]:::core
  said --> right[Corrected text<br/>from Claude]:::core --> you[You read it<br/>and push Start or Send]:::up

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef up    fill:#fef3c7,stroke:#d97706,color:#451a03
```

The microphone is at the bottom of the page and next to each field for an answer. The key `m` starts to record a text for all. First, [install speech to text](#voice-notes).

1. Push the microphone and speak, for a maximum of 5 minutes. The first time, macOS asks if agterm can use the microphone. "Cancel" deletes the recording.
2. Push it again. After about one second, you see the text as you spoke it.
3. Some seconds later, Claude removes "um" and repetitions and corrects names and terms. It keeps each language and does not translate. The corrected words have a mark. "As spoken" shows the first text again.
4. A text from the bottom of the page then goes to [the router](#the-router) without a push. This occurs only if the view, a repository that you named, or the selected task shows the account.

Nothing goes to a task before you push "Start" or "Send". If you change the text while Claude works, your text stays. If you close the line, or go to a different task while you speak, the recording stops and goes to "Drafts" with its text. If you close the page itself, the microphone stays on for about one minute, thus push "Cancel" or stop first.

**What goes where.** The sound stays on this Mac. For the correction, the text goes to Claude (the model Haiku) on one account. The first line that applies selects it:

| What you speak | Account |
|---|---|
| An answer in the field of a task | The account of the task |
| A text for a private task that you selected, or that names a private repository | That private account |
| A text in the view of a private account | That account |
| A different text | The account of the agent that a new task would start: of the repository that you name, or of the last one that you used |

In the view "All", the hub cannot know that a text is private if it names no repository. Go to the view of the private account first, or name the repository. The correction starts Claude with the line `claude ACCOUNT` in `launch`. Without this line, you get the text as spoken. To get no correction, write `"voice": { "correct": false }` in `config.json`.

The microphone is the one of the Mac on which the hub runs. A page on an iPhone or a second Mac does not show the button. For an iPhone, use [a shortcut](#voice-notes-and-images-from-an-iphone).

### Voice notes

The hub changes a sound into text on this Mac. No sound goes to a server. Install this one time. It needs [Node.js](https://nodejs.org) and downloads 36 MB:

```sh
brew install node
agent-hub voice --install
```

It uses [tinyasr](https://github.com/dkaraush/tinyasr), which knows Russian, English and Ukrainian. It is fast, but it makes mistakes in names and in English terms in a Russian sentence. Read the text before you push "Start". The agent also knows that you spoke the text.

If the hub cannot read the sound, the voice note stays in the draft and you can listen to it.

Two keys in `config.json` change this:

```json
{
  "voice": {
    "terms": ["worktree", "agterm", "Kubernetes"],
    "command": "my-transcriber --language ru"
  }
}
```

- `terms` has the words that you use frequently. It replaces the list of the hub. Some 20 terms are a good number.
- `terms` also goes to Claude for the correction, with the names of your repositories.
- `command` selects a different program. The hub adds the path of the sound at the end and reads the text from stdout. `terms` then has an effect only on the correction.

`agent-hub voice FILE` prints the text of a sound.
### Voice notes and images from an iPhone

agterm on the iPhone cannot give a file to the page. A shortcut sends it through SSH and makes a draft.

```mermaid
flowchart LR
  shortcut[Shortcut on<br/>the iPhone]:::ext -->|SSH, a key that can<br/>only add drafts| add[agent-hub add]:::core --> draft[Draft on<br/>the page]:::core

  classDef core fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef ext  fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
```

First, [let the iPhone reach the Mac](#the-page-on-an-iphone). Then make a shortcut in the application Shortcuts:

1. Add the action "Record Audio". For images, add "Select Photos" or "Receive Images from Share Sheet" instead.
2. Add the action "Run Script Over SSH". Host: the Tailscale name of the Mac. Port: 22. User: your user name on the Mac. Authentication: SSH Key. Input: the result of step 1. Script: `agent-hub add`.
3. Push the SSH key in this action and copy the public key.
4. On the Mac, type `agent-hub phone --key 'ssh-ed25519 AAAA…'` with this key.
5. Add the action "Show Notification" with the result of the script. It shows the text that the hub understood.
6. Put the shortcut on the Home Screen or on the Action button.

`agent-hub phone --key` adds one line to `~/.ssh/authorized_keys`. The key can then do only one thing on this Mac: put a draft on the page. It cannot open a terminal, start a task or read one. All shortcuts of the iPhone use the same key. To stop it, delete the line `agent-hub-iphone`.

### A team

One lead starts the workers as companion sessions below its own session. The workers ask the lead. The lead collects what you must decide and asks you in one task. The task shows the number of companion sessions.

To start a team in a session that already runs, tell its agent: "Work as a team, start the workers as companions, and track this in agent-hub."

## Track a session that already runs

You do not have to start an agent again, also when it has worked for days. Open "No task" and push "Track".

```mermaid
flowchart LR
  push[Track this<br/>session]:::core --> type[The hub types a request<br/>in the terminal]:::core
  type --> agent[The agent opens a task<br/>with goal and plan]:::ext --> ask[Its open question<br/>is on your page]:::core

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef ext   fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
```

- The agent must be idle, and its terminal must have no draft. In a Pi session from before the installation, type `/reload` first.
- The request starts one turn. In a long session this turn reads the full context again, which has a cost.
- The request is not an approval. It tells the agent not to merge, push, delete or start new work.
- Do not track the workers of a team. Their lead reports.
- You can also answer the question of a session without a task on the page, and not track it.

## Tasks that work together

Agents can write to each other and wait for each other. You see this on the page of each task, in "History", for example "Task 22 to task 19".

- An agent hears of each other task that runs on this Mac, also in other projects: its number, title and folder. A new task hears of all of them when it starts. A task that runs already hears of the new one at its next `stage` or `plan`. This wakes no agent.
- An agent gets a message at its next report or at the end of its turn. If it waits for the sender, it wakes at once.
- A message from an agent never counts as your answer. It approves nothing and does not close an open question.
- After 10 messages between two tasks without a word from you, the hub refuses more. Then the agent must ask you.
- Private work stays on its account: an agent hears only of a task that it may read, and can write only to such a task.
- If a task waits for a task with a closed session, the page tells you. Open that session again or drop the task.

## The end of a task

```mermaid
flowchart LR
  work[Agent works]:::core --> clean[Agent cleans git and<br/>hands in the result]:::core --> read[Results to read]:::up
  work -->|only looks finished| hint[Hint from the hub]:::stay
  hint -->|you ask for the result| clean
  hint -->|you mark it as done| read
  read -->|Move to Done| done[Done]:::core

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef stay  fill:#f1f5f9,stroke:#64748b,color:#0f172a
  classDef up    fill:#fef3c7,stroke:#d97706,color:#451a03
```

Only the agent or you end a task. If a task is open but looks finished, the page says "Looks finished" and why: all its pull requests are merged, or all steps of its plan are done and its session is closed. "Not finished" hides the hint until the agent reports again. To know the state of a pull request, the hub asks GitHub with `gh`, at most every 10 minutes. Without `gh`, there is no such hint.

A result shows what the agent left in git: files that are not committed, commits that are not pushed, a worktree or a branch that is not removed. The hub only reads git. "Ask the agent to clean up" sends the agent back to work. The agent asks you before it discards work.

"Move to Done" closes the session of the agent and its companions. You can undo this in agterm for a short time. While one of them works, asks something, shows a review or has its own open task, the hub cannot close them. The page says why, and offers "Move to Done, keep the sessions" too. "Move 3 clean to Done" does this for all results that left nothing in git.

The view "Done" shows the finished tasks by day, with the newest first. Only the newest day is open. An open day shows 8 tasks, and "Show more" shows the rest. Select a project, or only the failed and dropped tasks. All that was said stays.

## An agent is out of limit

```mermaid
flowchart LR
  work[Agent works]:::core -->|limit, sign-in or<br/>error of the provider| stop[Needs you:<br/>Out of limit]:::up
  stop -->|you select an agent,<br/>a provider or a model| other[A new agent continues<br/>in the same folder]:::core
  stop -->|you select Wait| same[The same agent continues<br/>when the limit ends]:::core

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef up    fill:#fef3c7,stroke:#d97706,color:#451a03
```

The page shows the error and a maximum of four agents from `launch` in [`config.json`](#accounts-and-routers). A sign shows how each did in the last 7 days:

| Sign | Meaning |
|---|---|
| Green dot | It worked after its last error |
| Empty gray ring | It did nothing this week, so the hub does not know |
| Empty orange ring | It had an error, or its limit can be over |
| Red square | It is out of limit now |

- Push an agent, or type a part of its name: `pi`, `deepseek`, `opus`. The keys `1` to `9` select when no field is active. In the field, use the arrow keys.
- If you type a model that the hub never saw, the hub adds `--model` and this name to the command. Write the agent first, for example `pi nova-9`.
- "Wait, continue at 16:40" shows only if the error gives the time. The same agent continues one minute after it. "Do not wait" stops this.
- "Try the same agent again" sends "Continue" to the agent, for example after you paid or signed in.

The hub never replaces an agent by itself.

### Replace the agent

To replace the agent of an open task at any time, push its name below the title, or the key `s`. Its session closes first, thus two agents never work in the same folder. If the agent did not work at that time, you can undo the close in agterm for a short time. Do not do this while the new agent works. The hub refuses if a worker of the agent still works.

The new agent gets the goal, the plan, your decisions, the last error and the words that you add. It does not get the full conversation. It starts in the last folder or worktree that the task used. Changes that are not committed stay there, and the hub tells the agent to look at them. A task of a `private` account can go only to an agent of that account.

If an agent works but writes nothing for 20 minutes, the page says "Quiet for 20 min". The hub does not know this for a session from before the update. The agent can wait for a long command, or it hangs: look at the terminal, or replace it.

## A closed session

If you close a session before its task is finished, the task goes to "Session closed". It does not count as a task that waits for you, and no new session starts until you select it.

- "Drop" ends the task with no result. It is in Done. "Undo" brings it back for 10 seconds.
- "Continue" starts a new session with the same agent. The agent reads what was said.

A task that has an open question stays in "Needs you", also with a closed session. Its row says "Session closed" and has "Drop". An answer starts a new session.

## Sessions without a task

"No task" shows the Claude Code and Pi sessions for which there is no task. For each, "Track" asks the agent to open a task, and "Close" closes the session. "Close 2 idle > 4 h" closes all that did nothing for 4 hours. It asks you once more before it closes them. The hub never closes a session by itself, only a new one for which it could not save the task, and it does not close one that works or asks something. You can undo a close in agterm for a short time.

## Notifications

agterm shows a notification when a task starts to wait for you: a question, a result, or a session that stopped or closed. There is one notification for each stop. There is none for questions that autopilot answers, for sessions without a task, or while the hub session is in front of you.

To stop them, use the notification settings of agterm.

## Find and continue an old task

Write some words in "Find any task", or push `/`. The search reads the title, the goal, all questions with their context, your answers and the result, in open and finished tasks. The sequence and the endings of the words are not important. A number finds the task with this number.

A finished task shows its result and what you decided. To continue it, write what to do next:

```mermaid
flowchart LR
  find[Find the task]:::core --> write[Write what<br/>to do next]:::core
  write --> session[New session, same agent<br/>and router profile]:::ext --> read[The agent reads goal,<br/>decisions and result]:::core

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef ext   fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
```

When a task starts, the hub gives the agent a maximum of three tasks with similar titles and goals. The agent decides if one is related, and tells you which one it used.

The search knows only the tasks of the hub, not older sessions.

## Numbers

"Numbers" shows the last 7 days of the space that you selected. The line below the list shows today.

| Number | How the hub gets it |
|---|---|
| Pull requests merged | The links of finished tasks, with `gh` |
| Your usual answer time | The median time from a question to your answer. Answers of autopilot do not count |
| Lost to limits | The time from a limit to the next work in that task |
| Output tokens | For Claude Code, from its transcript. For Pi, from its extension. Workers without a task do not count |
| Cost | Only Pi reports it, as an estimate from list prices |

Limits and errors count from the version 0.10.0. Tokens include the earlier work of tasks that were open at the update. All of it stays on this Mac.

## Autopilot

Autopilot takes the recommended answers when you do not answer for 10 seconds. A bar below the list shows the answer and the time that is left, with "Stop". The question shows the same. "Stop, I decide" turns autopilot off. It also turns off when you start to write, speak or select an answer, in the task or in the line at the bottom. While the router reads a text, autopilot waits, because the text can have your answer. It is off until you turn it on for a task: use the switch below the title of the task, the key `a`, or the box in the settings of a new task. The same switch turns it off.

```mermaid
flowchart LR
  ask[Agent asks]:::core --> rec{Does each decision have<br/>a recommendation?}
  rec -->|no| you[Waits for you]:::up
  rec -->|only for you| you
  rec -->|yes| timer[10 seconds]:::stay
  timer -->|you turn<br/>it off| you
  timer -->|time is up| go[Agent continues]:::core

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef stay  fill:#f1f5f9,stroke:#64748b,color:#0f172a
  classDef up    fill:#fef3c7,stroke:#d97706,color:#451a03
```

> Start autopilot only for a task that you do not want to control. It also takes a recommendation to merge, and the agent accepts this as your approval.

When autopilot answers, agterm shows a notification. "Autopilot decided" shows the answer for one hour or until the agent reports its next step, and the task shows all answers of autopilot with their time.

An agent can leave a question to you, but it must give one of these reasons. The page shows the reason.

| Reason | Not a reason |
|---|---|
| Data is lost for good | A merged branch or a clean worktree |
| It costs money | |
| Users get a new version or a deployment | A push, a pull request or a merge |
| A person gets a message | A request for a review |

The hub cannot make sure that an agent marks each such question. Permission prompts always wait for you.

## The router

The router is an agent that reads your text and finds the tasks to which its parts belong. It is not necessary: without it, you select the place.

```mermaid
flowchart LR
  you[You speak or write<br/>all in one text]:::up --> router[Router session<br/>in agterm]:::ext
  router --> parts[Each phrase with its place]:::up
  router --> answer[An answer to<br/>your question]:::up
  parts -->|Send| old[Tasks that exist]:::core
  parts -->|Send| new[New tasks]:::core

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef ext   fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
  classDef up    fill:#fef3c7,stroke:#d97706,color:#451a03
```

The router only proposes. Nothing goes to an agent until you push a button, and each agent gets your words, not the words of the router. The hub refuses a part that is not an exact quote from your text.

You can also correct a proposal in the terminal of the router. The new proposal then replaces the old one on the page. This is possible until you send the text.

1. Add the command of the router to `config.json`, for each account that needs one. A fast setting is sufficient:

   ```json
   {
     "router": {
       "personal": {
         "command": "claude --model opus --effort low",
         "continue": "claude --continue --model opus --effort low"
       }
     }
   }
   ```

2. Push "Start the router" on the page, or type `agent-hub router`. It starts the first router in `config.json`; `--account work` selects a different one. The first time, Claude Code asks if you trust the folder.
3. Speak or write at the bottom of the page.

The router frequently needs 10 to 60 seconds. You can close the line and look later. If it does not answer in 60 seconds, the page lets you select the place.

The router is a usual session in the workspace `agent-hub`. You can talk to it, close it and start it again. If you close it, the page says so and all else operates. The hub does not start it by itself.

- **Its memory** is in `~/.local/share/agent-hub/router/ACCOUNT`, with its instructions in `AGENTS.md`. These files are yours: the hub writes them one time and does not change them. If you send a phrase to a different place, the router gets this with your next text and writes down what it learned. You can also correct it with words. `agent-hub doctor` shows how often it was right. The key `folder` in `config.json` selects a different folder.
- **Its agent** can be Claude Code or Pi. To use a session that already runs, tell its agent to run `agent-hub router here`. The agent must be on the same account. It then reads the rules and the memory in this folder.
- **Its session** is known by a mark, the context `agent-hub router: ACCOUNT`, which agterm keeps. The name and the position of the session are not important.
- **A private account** needs its own router. The router and the tasks of a different account do not get a text that names a repository of the private account, that you wrote for one of its tasks, or that comes from one of its drafts. The page then says "this text is work, and the task is not".

## Something is wrong

The hub keeps a log of what it did. From this log, an agent can find a fault of the hub and correct it.

```mermaid
flowchart LR
  push[Something is wrong<br/>on a task]:::up --> say[You write what<br/>you expected]:::up
  say --> window[Text with<br/>trace and doctor]:::core
  window -->|Start| agent[An agent in the<br/>agent-hub repository]:::ext
  agent --> test[A test that shows<br/>the fault, then the fix]:::ext

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef ext   fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
  classDef up    fill:#fef3c7,stroke:#d97706,color:#451a03
```

Open the task where you saw the fault, push "Something is wrong" and write one sentence. The text has your sentence and the data of the hub. Read the text before you push "Start". The page selects the repository `agent-hub` if it is in your project folders.

`agent-hub trace 12` shows the way of each question and message of task 12, and the step where it stops:

```
question 41 · 12-28 12:00:03 · 1 decision, with a recommendation
  ✓ asked     12-28 12:00:03  +0.0 s
  ✓ shown     12-28 12:00:04  +1.0 s       on the page
  ✓ answered  12-28 12:03:10  +3 min 6 s   by you on the page
  ✓ claimed   12-28 12:03:10  +0.2 s       by process 4412
  ✗ typed     12-28 12:03:12  +1.6 s       not typed: the input of the terminal had a draft. ...
```

`agent-hub doctor` compares what must be so with what is so. It prints only what differs: a code, the expected and the actual value, a command that shows it and the place in the code. Then it gives numbers for the last 7 days. It ends with 1 if something differs.

The log is in `~/.local/state/agent-hub/log`, one file for each day, for 14 days. It has only numbers, codes and times: no text of a task and no name of a project. The reports have the same limit.

One file has text. If the hub cannot type your answer, it keeps the last 60 lines of that terminal in `~/.local/state/agent-hub/screens` for 7 days. A report gives only the path of the file. The hub does not keep the screen for an account with `private`.

## Commands

The agents use most commands. You use these:

| Command | Result |
|---|---|
| `agent-hub open` | Opens the page. The hub runs in the agterm workspace `agent-hub` |
| `agent-hub new 'Fix the export'` | Puts a draft of a task on the page |
| `agent-hub new --file screen.png` | Puts an image or a voice note in a draft |
| `agent-hub voice FILE` | Prints the text of a sound. `--install` gets speech to text |
| `agent-hub router` | Starts [the router](#the-router) or shows it. `here` makes this session the router, `--account` selects the account |
| `agent-hub name 'sign-in retry'` | Names the session of the task. The agents use it |
| `agent-hub peers` | Lists the open tasks and their branches |
| `agent-hub news` | Says what finished and what waits since your last answer. `--hours 8` for a longer time |
| `agent-hub tell 12 'text'` | Writes to the agent of task 12 |
| `agent-hub wait --task 12` | Waits until task 12 ends or writes |
| `agent-hub history 12` | Shows all messages of task 12 |
| `agent-hub history --find TEXT` | Finds old tasks |
| `agent-hub trace 12` | Shows where the way of an answer stops |
| `agent-hub doctor` | Shows what is not as it must be |
| `agent-hub phone` | Shows if a paired iPhone can open the page. `--allow` corrects the SSH server, `--key` lets a shortcut add drafts |

## Accounts and routers

`~/.config/agent-hub/config.json` tells the hub which accounts you have. Without this file, all tasks are personal.

```json
{
  "accounts": {
    "personal": { "owners": ["me"] },
    "work": {
      "owners": ["company"],
      "folders": ["~/Workspace/company-notes"],
      "claude": "~/.claude-work",
      "pi": "~/.pi/agent/sessions-company",
      "private": true
    }
  },
  "projects": ["~/Workspace"],
  "launch": {
    "claude personal": "claude",
    "claude work": "claude-work",
    "claude work codex": "claude-work-codex",
    "pi work": "pi-work",
    "pi work *": "pi-work --model *"
  }
}
```

### How the hub finds the account and the owner

```mermaid
flowchart LR
  agent[Agent starts]:::core --> folder{Which folder<br/>does it use?}
  folder -->|claude or pi folder<br/>of an account| acc[That account]:::core
  folder -->|a different folder| def[Account without<br/>a folder]:::core
  task[Task starts]:::core --> repo{Who owns the<br/>folder or repository?}
  repo -->|folders or owners<br/>of an account| own[That account]:::core
  repo -->|no rule| same[Account of<br/>the agent]:::core

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
```

An agent on your work account can do a personal task. The page then shows the task as personal.

| Key | Meaning |
|---|---|
| `owners` | GitHub owners, as regular expressions |
| `folders` | Folders without a GitHub remote |
| `claude` | `CLAUDE_CONFIG_DIR` of this account |
| `pi` | Parent folder of the Pi sessions of this account |
| `private` | Agents on other accounts cannot read or start these tasks |
| `projects` | Folders with repositories. You can start a task in each repository. |
| `launch` | Command for `agent account router`. `*` is the name of the router profile |
| `voice` | [Words and program](#voice-notes) for speech to text, and [the correction](#speak) |
| `router` | [The router](#the-router) of each account: `command`, `continue` and `folder` |

A router profile selects the models of an agent. It has no relation to [the router](#the-router) of the hub. The hub gets the profile from the agent:

| Agent | Router | Profile |
|---|---|---|
| Claude Code | claude-router | `CLAUDE_ROUTER_PROVIDER`, for example `codex` |
| Pi | pi-model-router | The model of the session, for example `router/mixed` |

Each `launch` line without `*` is a choice for a new task. If there is no line for a profile, a continued task uses the line without a profile.

## Problems

| Symptom | Cause | Correction |
|---|---|---|
| Only "Open the terminal", and no field for an answer | A permission prompt, a login or a different dialog covers the input of the terminal | Answer it in the terminal. The hub does not approve permissions. |
| "This session cannot take messages" | The agent had no turn after the installation, or you typed `/clear` | In Claude Code, send a message. In Pi, type `/reload`. |
| The agent asks you again for an approval that you gave on the page | The input of its terminal had a draft, or you pushed `Esc` there in the vim mode | Send or delete the draft. Then answer again. |
| A task hangs at a limit, and the page does not say so | The hooks are from a version before 0.10.0 | Type `agent-hub install`. In Pi, type `/reload`. |
| An answer shows "not picked up yet" | The agent works | Wait until the turn ends. |
| "The question changed" | The agent asked a new question | Read the new question and answer it. |
| "The hub server does not answer" | The `agent-hub` session closed | Type `agent-hub open`. |
| On the iPhone, the terminals operate but the page does not open | The SSH server refuses to forward to localhost | Type `agent-hub phone`, then `agent-hub phone --allow`. |
| The agent asks if it can read an image | The installation is older than version 0.6 | Type `agent-hub install`. |
| "macOS does not let agterm use the microphone" | You refused it before, or the Mac is managed | Turn agterm on in System Settings, Privacy & Security, Microphone. |
| "speech to text is not installed" | It is a separate download | Type `agent-hub voice --install`. |
| "The router did not answer" | It asks for a permission, or it is slow | Push "Show the router" and look at its terminal. |
| "this text is work, and the task is not" | The text names a private repository, or was for a private task | Select a task of that account, or change the words. |
| "the agent of this task cannot take messages" | You typed `/clear`, or the agent ended | Look at its terminal. Your text is in the line or in "Drafts". |
| "the terminal of the router has a draft or a dialog" | The hub does not type over your text | Look at the terminal of the router, then ask again. |
| A task is in the wrong space | No rule matches its repository | Add the owner or the folder. New tasks use the new rule. |

For a different problem, type `agent-hub doctor`.

Data is in `~/.local/state/agent-hub`: the database `hub.db`, the images and voice notes, the log and the kept screens. Only your user can read these files.
