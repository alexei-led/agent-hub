"""A brief: one Markdown page with everything the user has to decide now.

## Which fix do you want?
A retry can send one invoice twice. The client cannot see that the first request succeeded.
- [ ] Add an idempotency key (Recommended) :: One new column. Safe to repeat.
- [ ] Turn retries off :: No code risk. A failed export then needs a manual run.
"""

from __future__ import annotations

import re
from typing import Any

Decision = dict[str, Any]
OPTION = re.compile(r"^\s*[-*] \[[ xX]?\]\s+(.+)")


def choice(option: str) -> dict[str, Any]:
    text, _, why = option.partition(" :: ")
    plain = re.sub(r"\s*\(recommended\)\s*", " ", text, flags=re.IGNORECASE).strip()
    return {"text": plain, "why": why.strip(), "pick": plain != text.strip()}


def decision(question: str, context: str, options: list[str]) -> Decision:
    return {"question": question.strip(), "context": context.strip(), "options": [choice(o) for o in options]}


def parse(markdown: str) -> list[Decision]:
    intro, *parts = re.split(r"^## +", markdown, flags=re.MULTILINE)
    found = []
    for part in parts:
        question, _, rest = part.partition("\n")
        lines = [line for line in rest.splitlines() if line.strip() != "---"]
        options = [match[1] for line in lines if (match := OPTION.match(line))]
        context = "\n".join(line for line in lines if not OPTION.match(line))
        found.append(decision(question, context if found else f"{intro.strip()}\n\n{context}", options))
    return found


def fault(decisions: list[Decision]) -> str:
    """Why the user could not decide from this brief."""
    if not decisions:
        return "the brief has no decision: start each one with '## Question?'"
    for item in decisions:
        if not item["question"]:
            return "ask a question"
        if not item["context"]:
            return (
                f"'{item['question']}' has no context. The user runs many tasks and does not remember this one. "
                "Say in 2 to 5 short lines what it is about, what you found and what depends on the answer"
            )
        if sum(option["pick"] for option in item["options"]) > 1:
            return f"'{item['question']}' has more than one recommended answer"
    return ""


def render(decisions: list[Decision]) -> str:
    """The brief again as Markdown, for an agent that continues the task."""
    return "\n".join(
        "\n".join(
            [
                f"## {item['question']}",
                item["context"],
                *(
                    f"- {option['text']}{' (Recommended)' if option['pick'] else ''}{' :: ' if option['why'] else ''}{option['why']}"
                    for option in item["options"]
                ),
            ]
        )
        for item in decisions
    )


def compose(decisions: list[Decision], answers: list[str]) -> str:
    if len(decisions) == 1:
        return answers[0]
    return "\n".join(
        f"{number}. {item['question']}\n   {answer}"
        for number, (item, answer) in enumerate(zip(decisions, answers), 1)
    )


def recommended(decisions: list[Decision]) -> list[str] | None:
    """The recommended answer to every decision, or None if one has none."""
    picks = [next((option["text"] for option in item["options"] if option["pick"]), "") for item in decisions]
    return picks if picks and all(picks) else None
