"""Declarative chat rules. Generated text is never executed as code or SQL."""

from collections import defaultdict
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Term = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]
Clause = Annotated[list[Term], Field(min_length=1, max_length=16)]


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actor: Literal["author", "recipient", "participant", "channel"]
    cues: list[Clause] = Field(min_length=1, max_length=4)
    play: str = Field(min_length=10, max_length=700)


def matches(activity, rules):
    """Conjunctive keyword groups, each scoped to one current channel."""
    person = activity["supported_person"]
    channels = defaultdict(list)
    for e in activity["events"]:
        p = e["payload"]
        channels[p["channel_id"]].append(p)
    found = []
    for channel, messages in channels.items():
        author = any(p.get("author") == person for p in messages)
        recipient = any(
            person in (p.get("mentions") or [])
            or p.get("requested_by") == person
            or person in (p.get("text") or "")
            for p in messages
        )
        active = {
            "author": author,
            "recipient": recipient,
            "participant": author or recipient,
            "channel": True,
        }
        text = "\n".join(
            p.get(k) or ""
            for p in messages
            for k in ("text", "task_name", "request_text", "result_text")
        ).casefold()
        for index, rule in enumerate(rules):
            if active[rule.actor] and all(
                any(term.casefold() in text for term in group) for group in rule.cues
            ):
                found.append((index, channel))
    return found
