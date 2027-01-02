# agent-hub

One page for all the tasks of your coding agents. You start tasks, answer questions and read results there.

![The agent asks and stops, the question shows on your page, you answer, and the agent continues](docs/loop.svg)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/page-dark.png">
  <img src="docs/page-light.png" alt="The list of tasks, one task with its question, and one text whose phrases go to three places">
</picture>

It operates with Claude Code and Pi in [agterm](https://agterm.com), on your Mac only.

## Install

1. Install the program with [Homebrew](https://brew.sh), then connect it to your agents:

   ```sh
   brew install alexei-led/tap/agent-hub
   agent-hub install
   ```

2. In each open Pi session, type `/reload`. Claude Code sessions find the hub at their next turn.
3. Type `agent-hub open`. The page opens in agterm.
4. Push the line at the bottom of the page, or the key `n`, and write what must be done. For an agent that already works, open "No task" in the list and push "Track".

`agent-hub install` adds hooks to Claude Code, an extension to Pi, and a skill for the agents. It makes a copy of each settings file before it changes the file.

To update, type:

```sh
brew upgrade agent-hub
```

The server and the page change to the new version in some seconds. In Pi, type `/reload`. If you update from a version before 0.10, also type `agent-hub install`. From a version before 0.6, also type `agent-hub open`.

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
- The page also shows sessions without a task. You can track them without a new start.
- agterm shows a notification when a task starts to wait for you.
- If an agent is [out of limit](docs/guide.md#an-agent-is-out-of-limit), the page says so. A different agent, provider or model continues the task with one push.
- [Numbers](docs/guide.md#numbers) shows the week: finished tasks, your answer time, tokens, and the time that limits cost you.
- You can close a session and continue its task later. The new agent uses the same account and router profile.
- You can add images and voice notes to a text, also [from an iPhone](docs/guide.md#voice-notes-and-images-from-an-iphone). Speech becomes text on your Mac.
- [Push the microphone](docs/guide.md#speak) and speak a task or an answer. Claude removes "um" and corrects names. You see the text before it goes to a task.
- [Say all in one text](docs/guide.md#say-or-write-anything): work, answers and questions. [A router](docs/guide.md#the-router), if you want one, finds the place of each phrase, and you correct it before it goes out.
- [Tasks write to each other](docs/guide.md#tasks-that-work-together) and wait for each other. You see their messages.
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
