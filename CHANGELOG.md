# Changelog

## Unreleased

- The page shows a change at once: a report of an agent in less than 0.1 s, a change in agterm in less than 0.4 s. It asks nothing while nothing changes.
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
