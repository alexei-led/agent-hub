# Changelog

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
