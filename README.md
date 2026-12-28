# agent-hub

One page for all the tasks of your coding agents. You start tasks, answer questions and read results there.

![The agent asks and stops, the question shows on your page, you answer, and the agent continues](docs/loop.svg)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/page-dark.png">
  <img src="docs/page-light.png" alt="The list of tasks, and one task with its goal, two decisions, answers and recommendations">
</picture>

It operates with Claude Code and Pi in [agterm](https://agterm.com), on your Mac only.

## Install

1. Get the [latest release](https://github.com/alexei-led/agent-hub/releases/latest). Replace `vX.Y.Z` with its number:

   ```sh
   git clone --branch vX.Y.Z https://github.com/alexei-led/agent-hub ~/.local/share/agent-hub
   ~/.local/share/agent-hub/bin/agent-hub install
   ```

2. Start your Claude Code sessions again. In Pi, type `/reload`.
3. Type `agent-hub open`. The page opens in agterm.
4. Type a new task at the bottom of the page. For an agent that already works, tell it: "Track this work in agent-hub."

The installation adds hooks to Claude Code, an extension to Pi, and a skill for the agents. It makes a copy of each settings file before it changes the file.

To update, get the new tag and close the `agent-hub` session in agterm. Then type `agent-hub open`:

```sh
git -C ~/.local/share/agent-hub fetch --tags
git -C ~/.local/share/agent-hub switch --detach vX.Y.Z
```

## What it does

```mermaid
flowchart LR
  work[Agent works]:::core -->|asks you| you[Waiting for you]:::up
  work -->|waits for CI<br/>or a person| other[Waiting for<br/>someone else]:::stay
  work -->|stops without<br/>a reason| quiet[Hub asks<br/>the agent]:::core
  quiet -->|no reason| you
  you -->|you answer| work
  other --> work
  work -->|finishes| done[Result]:::core

  classDef core  fill:#ecfdf5,stroke:#059669,color:#064e3b
  classDef stay  fill:#f1f5f9,stroke:#64748b,color:#0f172a
  classDef up    fill:#fef3c7,stroke:#d97706,color:#451a03
```

- One task has one lead agent. Its workers speak to the lead, not to you.
- If a session has no task but asks you a question, the page also shows it.
- You can close a session and continue its task later. The new agent uses the same account and router profile.
- [Autopilot](docs/guide.md#autopilot) takes the recommended answers for the tasks that you select.

The hub does not make plans, select models or approve permissions.

## Documents

| Document | For |
|---|---|
| [User guide](docs/guide.md) | Page, commands, accounts, problems |
| [Architecture](docs/architecture.md) | Changes to the code |
| [Skill](skills/agent-hub/SKILL.md) | Instructions that the agents read |

The idea comes from the [agterm-hub of Umputun](https://share.umputun.dev/0yw099wFz64aFQGeYIXeNw/). This is a different, smaller program.

[AGENTS.md](AGENTS.md) tells you how to change and release the program. The license is [MIT](LICENSE).
