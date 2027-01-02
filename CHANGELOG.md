# Changelog

## 0.10.0 (2027-01-02)

- A task whose agent is out of limit no longer hangs without a word. It goes to the top of "Needs you" as "Out of limit", with the error and the agents that can continue it. Select one, or type an agent, a provider or a model, also one that the hub does not know. If the error says when the limit ends, "Wait" lets the same agent continue then. The same card shows if an agent cannot sign in or its provider has an error. After the update, type `agent-hub install` one time, and `/reload` in Pi.
- You can replace the agent of each open task at any time: push its name below the title, or the key `s`. The new agent gets the goal, the plan, your decisions and your words, and works in the same folder.
- If a working agent writes nothing for 20 minutes, the page says "Quiet for 20 min" and offers to replace it. The hub never replaces an agent by itself.
- More places take your words. `1, but keep it small` selects an answer and adds to it, and the page shows what it sends. You can also add words to all the answers of a question with some decisions.
- After your answer, the next task that waits for you opens. "Undo" stays in sight and brings you back.
- "Numbers", or the key `w`, shows the last 7 days: finished tasks, merged pull requests, your usual answer time, the time that limits cost you, and for each agent its tasks, output tokens and stops. Each task shows its output tokens too. Limits count from this version.

## 0.9.0 (2026-12-30)

- Agents hear of each other. A new task hears of all tasks that run on this Mac, also in other projects, and they hear of it at their next `stage` or `plan`. Before, only a new task saw the tasks of the same repository. Tasks of a private account stay on that account.
- If you correct the router in its terminal, its new proposal replaces the old one on the page. Before, the router made a draft, and the old proposal stayed. A router that you already started gets this too.

## 0.8.0 (2026-12-30)

- One line at the bottom of the page takes all: work, an answer, a question. It replaces the window for a new task. You see where each phrase goes, change its place with one push, and take all of it back for 10 seconds.
- Agents of different tasks can write to each other (`agent-hub tell 12 'text'`) and wait for each other (`agent-hub wait --task 12`). The waiting agent wakes when the other task ends or writes. You see the messages in "History". They never count as your answer.
- The router divides one text: each phrase goes to its own task, a new task starts, a question to you gets its answer. It also answers questions such as "What happened while I was away?" (`agent-hub news`). If you correct a place, the router learns it. If you started a router before, delete `AGENTS.md` and `.claude/settings.json` in its folder and start it again, so that it gets the new rules and may run the new command.
- Autopilot waits while the router reads your text, and stops for a task that you answer at the bottom of the page.
- If you change one draft on two pages, the hub keeps both texts. A change that you did not save stays when the page loads again.
- An agent that starts a task sees the other open tasks in the same repository. `agent-hub peers` also shows their branches.
- A message from another Claude session no longer closes a question to you. Before, the hub took it for your answer in the terminal.
- A scheduled prompt (`/loop` or cron) and a message from a plugin, such as pi-crew, no longer close a question to you either.

## 0.7.2 (2026-12-30)

- A task from the page goes only to an agent of the account that you selected. Before, the first agent in the new session took it, also on a different account. If `config.json` starts the wrong account, the page now says so.
- A task from the page always reaches its agent. Before, an agent that started faster than the hub could stay without the task. If the hub cannot save the task, it closes the new session.
- A task that you drop before its agent starts does not start any more.

## 0.7.1 (2026-12-30)

- On an iPhone, "Show terminal" says which session to open in the list of agterm. Before, nothing seemed to happen, because the button selects the session only on the Mac.

## 0.7.0 (2026-12-30)

- Speak a task or an answer: push the microphone, speak, push again, or use the key `m`. The sound becomes text on this Mac. Then Claude removes "um" and repetitions and corrects names and terms, in the languages that you spoke. The corrected words have a mark, and "As spoken" shows the first text. Nothing goes to an agent before you push "Start" or "Send".
- If you close the window for a new task before an image or a voice note is ready, it goes to "Drafts". Before, you had to attach it again.

## 0.6.0 (2026-12-30)

- `agent-hub new 'Fix the export'` puts a draft of a task on the page from a terminal, a script or an agent. "Drafts" in the list shows them. You read and correct a draft in the window for a new task, and only you can start it.
- A new task can have images: drag a file to the page, push "Paste from the Mac" or `Cmd+V`, or type `agent-hub new --file screen.png`. The agent opens them.
- A new task can have a voice note. The hub changes it into text on this Mac, and you correct the text before you start. Install this one time with `agent-hub voice --install`. It needs Node.js.
- A shortcut on the iPhone can send a voice note, an image or a text to "Drafts". `agent-hub phone --key` gives it a key that can do only this.
- "Add" next to a similar task sends your text to that task and does not start a new one.
- The router: an agent with its own memory that says if a text is new work or a part of a task. You confirm it. Turn it on with `router` in `config.json`. The hub operates as before without it.
- Security: a web page in your browser could send commands to the hub inside a very large request. The hub now closes the connection of a request that it refuses. Update from all earlier versions.
- A new personal task on a work agent does not get the titles of similar private tasks any more. Personal agents could read them there.
- A text that you wrote to a busy agent does not close a question that the agent asks after that.

After this update, type `agent-hub install`, so that Claude Code can open the images, and `agent-hub open`, so that you can drag files to the page.

## 0.5.0 (2026-12-29)

- The list shows what waits for you first: "Needs you", "Results to read", "Session closed", then the answers of autopilot and the tasks that run. Before, autopilot stood above your questions.
- You can open and close the parts of the list. "Autopilot decided", "Waiting" and "No task" are closed at first.
- The countdown of autopilot is in a bar below the list, with "Stop".
- A task whose session closed is in "Session closed", with "Continue" and "Drop" on its row. It does not count as a task that waits for you, and it does not mark the hub session.
- "Undo" takes back a drop from the list or from a closed session for 10 seconds.
- "No task" has "Track" and "Close" on each session, and one button that closes those that are idle for more than 4 hours.
- "Done" shows the tasks by day. Only the newest day is open, with 8 tasks and "Show more".
- If "Move to Done" cannot close the sessions, the page says why and also offers "Move to Done, keep the sessions". Before, it only refused.

## 0.4.2 (2026-12-28)

- In the window for a new task, you can write again after you select an option. Before, a click on the text did not put the cursor there.
- The window for a new task keeps the cursor when an agent opens a task or when the page sends an answer.
- The fields of a task are not locked any more after a short loss of the connection.
- A draft stays if you close the window before the start is complete. Backspace does not close the window any more after a click on a button.
- On a phone, the window for a new task uses the full screen, also in landscape, and fits above the keyboard. "Start" stays on the screen while you write; in landscape with the keyboard, scroll to it. All buttons are large enough to touch.
- In the window for a new task, `Esc` in a list closes only the list, and a list of repositories stays at its position after a selection.
- The session of a task from the page gets a short English name in agterm. The agent gives it with the new command `agent-hub name`.
- A team starts in the agterm workspace of its repository, not in a new one.
- While you write a new task, the window shows similar tasks. Select one to open it in place of a second task.
- For a team, the new field "Workers" selects the agent of the workers. Without it, the lead decides.
- A new task is private if one of its repositories is private, not only the first one. Before, agents of other accounts could read such a task. Tasks from before keep their account.

## 0.4.1 (2026-12-28)

- `agent-hub phone` shows if a paired iPhone can open the page, also through Tailscale. `agent-hub phone --allow` corrects the SSH server for each localhost port. Before, a server with `DisableForwarding yes` showed terminals on the iPhone but no page.
- `agent-hub doctor` says when a paired iPhone cannot open the page.

## 0.4.0 (2026-12-28)

- "Something is wrong" on a task: write what you expected, and a new task for an agent gets your sentence with the data of the hub.
- `agent-hub trace TASK` shows the way of each answer to the agent, and the step where it stops.
- `agent-hub doctor` shows what is not as it must be, with the evidence, and numbers for the last week.
- The hub keeps a local log for 14 days: only numbers, codes and times. If it cannot type your answer, it also keeps the screen of that terminal for 7 days, but not for a private account.
- A command that cannot write the database says so in one line.
- After the update, type `/reload` in Pi.

## 0.3.2 (2026-12-28)

- The page operates in the agterm application on an iPhone and on a second Mac. Before, it showed only `not from this Mac`.

## 0.3.1 (2026-12-28)

- In a row with many repositories, "Autopilot on" does not cover their names any more.
- The terminal of the hub shows no error when a page closes its connection.

## 0.3.0 (2026-12-28)

- A new page: groups for autopilot, your decisions, results and work at the left, one task with its plan and history at the right. A colored word in each row says what the task is.
- A new task opens above the page with the key `n`. Write the text, and change a field only if the guess is wrong. The draft stays when you close it.
- Finished tasks have dates, a project filter and a filter for failed tasks. The list shows 50 and loads older ones when you ask.
- All results that you did not read stay on the page. Before, a result could disappear behind 50 newer ones.
- A result shows what the agent left in git, and one push asks the agent to clean up. Agents now clean git before they hand in a result.
- "Move to Done" also closes the companions of a team. One push moves all results that left nothing in git.
- A task that looks finished, for example with a merged pull request, says so. You ask for the result, mark it as done, or hide the hint.
- With several decisions, the answered ones fold, and one push selects all recommended answers.
- If you start to write or select an answer, autopilot stops for this task. After "Undo", its 10 seconds start again.
- `u` takes an answer back. `?` shows all keys.
- If the server stops, the page says so on all views and shows how old its data is.
- The page shows a change at once: a report of an agent in less than 0.1 s, a change in agterm usually in less than 0.3 s. Before, it took 1 to 2 seconds. The page asks nothing while nothing changes.
- A slow agterm does not stop the page any more.

## 0.2.1 (2026-12-28)

- You answer a question from the terminal in place. "Open the terminal" stays only for a permission prompt, a login or a different dialog, and the page shows its text.
- If an agent asks you only in the terminal, the hub tells it to ask on the page, with answers to select.
- Autopilot answers more often: an agent must give a reason if it leaves a question to you. The reasons are a deletion for good, a cost, a release and a message to a person.
- Autopilot is easy to see: its task goes to the top with a countdown and "Stop, I decide", agterm shows its answer, and the task keeps a list of its answers.
- The page shows the version of agent-hub that runs.
- `agent-hub open` starts the hub in its own agterm workspace, `agent-hub`.

## 0.2.0 (2026-12-28)

- Track a session that already runs: select it in "Sessions without a task" and push "Track this session". The agent opens a task with its goal, plan and open question.
- A new form for a task. Write plain text: the page finds the repositories, the agent and the agterm workspace, and you can change them. agterm creates the workspace.
- Start a team: one lead with companion sessions, and one place for its questions.
- Answer a session without a task on the page. Before, the page only opened its terminal.
- A task that waits, but asks you something in the terminal, is now in "Needs you".
- After an update, the server and the page change to the new version without a command. This starts with the update after this version.
- A notification when a task starts to wait for you.
- The page finds a question on the screen of each idle agent, also after a command such as `/reload-plugins`. It does not show a decision that comes later as a question for now.
- Autopilot shows the seconds until it answers, in the list and at the question. If it leaves a question to you, the page says why.
- Claude Code accepts an answer of autopilot as your approval. The text says that autopilot answered. Autopilot can open a pull request and ask for a review. Permanent deletions, costs, releases and messages to people stay with you.

## 0.1.2 (2026-12-28)

- Claude Code gets your answer from the page as your input. Before, an agent could refuse it as an approval and ask again in the terminal. Autopilot does not answer as you. A session that waits for you during the update gets one more answer the old way.
- A new task gives the agent the number of similar tasks, not their text.
- Correction in the guide: you do not have to start Claude Code sessions again after the installation.

## 0.1.1 (2026-12-28)

- Installation and updates with Homebrew: `brew install alexei-led/tap/agent-hub`, then `agent-hub install`.
- After an update, `agent-hub open` replaces the server of the old version.
- `agent-hub --version`.

## 0.1.0 (2026-12-28)

- One page in agterm for the tasks of Claude Code and Pi agents: decisions with context, answers and a recommendation, progress, and results.
- Start a task on the page: select the project, the agent and the router profile. agterm opens the session.
- Continue a closed or finished task in a new session with the same account and router profile.
- Autopilot for each task: it takes the recommended answers after 10 seconds.
- Search in all tasks. A new task gets the numbers of earlier tasks with similar titles and goals.
- Personal and work accounts. Agents on other accounts cannot read the tasks of a private account.
