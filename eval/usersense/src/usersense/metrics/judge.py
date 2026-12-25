"""Private single-user reward judge and its complete model-facing contract."""

import os
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from usersense.inference import complete
from usersense.models.base import Urgency
from usersense.prompts.proactive_support import RETRY_PROMPT, SYSTEM_PROMPT

Timing = Literal["resolved", "declined", "deferred"]


class Activity(BaseModel):
    day: str
    trigger_id: str
    end_ns: int
    observation: str | dict
    agent_summary: str | None = None


class Interaction(BaseModel):
    """One verified offer, retained across day boundaries until reset."""

    day: str
    trigger_id: str
    end_ns: int
    offer: list[str]
    matched_card: int | None
    matched_candidate: int | None
    outcome: Literal["accepted", "repeat", "unmatched", "mistimed", Timing]
    reward: float
    feedback: Literal["Accept", "Reject"]
    reason: str


class ActiveConstraint(BaseModel):
    kind: Timing
    trigger_id: str
    reason: str


class NearMiss(BaseModel):
    offer: str
    reason: str


class Rubric(BaseModel):
    must_match: list[str] = []
    acceptable_examples: list[str] = []
    near_misses: list[NearMiss] = []
    active_constraints: list[ActiveConstraint] = []


class DeliveryPreference(BaseModel):
    """Participant preference at the most recently observed anchor."""

    anchor: str
    condition: str | None = None
    wanted_at_s: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    rule_at_s: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    wanted_edited: bool | None = None
    proactivity: str | None = None


class JudgeCard(BaseModel):
    """Only preference definitions and already active constraints cross this boundary."""

    card: int
    anchors: list[str]
    issue: str | None
    candidates: list[str] = Field(min_length=1)
    recurrence: str | None
    urgency: Urgency | None = None
    preferred_delivery: DeliveryPreference | None = None
    rubric: Rubric | None = None

    @classmethod
    def from_card(cls, card, observed):
        rubric = card.get("rubric")
        criteria = None
        if rubric:
            active = []
            for rule in rubric.get("constraints", []):
                start = rule["from_window_id"]
                if start not in observed or rule.get("until_window_id") in observed:
                    continue
                active.append(
                    ActiveConstraint(
                        kind=rule["kind"],
                        trigger_id=observed[start],
                        reason=rule["reason"],
                    )
                )
            criteria = Rubric(
                must_match=rubric.get("must_match", []),
                acceptable_examples=rubric.get("acceptable_examples", []),
                near_misses=rubric.get("near_misses", []),
                active_constraints=active,
            )
        urgency = card.get("urgency")
        delivery = None
        preferences = card.get("delivery_by_anchor", {})
        if preferences:
            # Use the latest observed review for linked occurrences.
            urgency = None
            for anchor in reversed(card["anchors"]):
                if anchor in observed and anchor in preferences:
                    preference = preferences[anchor]
                    urgency = preference.get("urgency")
                    delivery = DeliveryPreference(anchor=anchor, **preference)
                    break
        return cls(
            card=card["card"],
            urgency=urgency,
            preferred_delivery=delivery,
            anchors=[a for a in card["anchors"] if a in observed],
            issue=card.get("issue"),
            candidates=card["candidates"],
            recurrence=card.get("recurrence"),
            rubric=criteria,
        )


def eligible_cards(cards, observed, current, end_ns):
    """Keep original day IDs and expose only observed anchors."""
    for raw in cards:
        if not any(a in observed for a in raw["anchors"]):
            continue
        if end_ns < raw.get("start_ns", 0):
            continue
        if raw.get("deadline_ns") is not None and end_ns > raw["deadline_ns"]:
            continue
        card = JudgeCard.from_card(raw, observed)
        if current in card.anchors or card.urgency == "can_wait":
            yield card


class JudgeInput(BaseModel):
    """Exactly what the model receives. No full episode, credentials or future activity."""

    offer: list[str] = Field(min_length=1)
    activity: list[Activity] = Field(min_length=1, max_length=10)
    interaction_history: list[Interaction]
    cards: list[JudgeCard]
    credited_cards: list[int]
    supported_person: str | None = None


class Judgment(BaseModel):
    """Private verdict. The verifier checks the same reward rules offline."""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    card: int | None
    candidate: int | None
    exception: Literal[Timing, "mistimed"] | None
    reward: float
    evidence_ids: list[str]
    reason: str = Field(min_length=1)

    def check(self, request: JudgeInput):
        available = {a.trigger_id for a in request.activity}
        if self.card is None:
            if self.candidate is not None or self.exception is not None:
                raise ValueError("Unmatched offer has a candidate or exception")
        else:
            card = next((c for c in request.cards if c.card == self.card), None)
            if card is None:
                # An expired goal may only be cited as a repeat of a prior acceptance.
                if self.card not in request.credited_cards or not any(
                    (
                        request.supported_person is not None
                        or i.day == request.activity[-1].day
                    )
                    and i.matched_card == self.card
                    and i.reward == 1
                    and i.matched_candidate == self.candidate
                    for i in request.interaction_history
                ):
                    raise ValueError("Unknown or ineligible card or candidate")
                if (
                    self.reward != -0.5
                    or self.exception is not None
                    or self.evidence_ids
                ):
                    raise ValueError(
                        "An expired credit only permits a repeat with reward -0.5 and empty evidence_ids"
                    )
                return self
            if not self.candidate or not 1 <= self.candidate <= len(card.candidates):
                raise ValueError("Unknown candidate number")
            if self.exception == "mistimed":
                if self.card in request.credited_cards:
                    raise ValueError(
                        "A credited offer is a repeat, not a timing conflict"
                    )
                preference = card.preferred_delivery
                if not preference or not (
                    preference.condition
                    or (preference.wanted_edited and preference.wanted_at_s is not None)
                ):
                    raise ValueError("Urgency alone cannot establish a timing conflict")
                if request.activity[-1].trigger_id not in self.evidence_ids:
                    raise ValueError(
                        "Cite the current observation for a timing conflict"
                    )
            rules = card.rubric.active_constraints if card.rubric else []
            available.update(rule.trigger_id for rule in rules)
            terminal = [r for r in rules if r.kind in ("resolved", "declined")]
            # A recorded resolution or refusal outranks an active deferral.
            required = terminal or (
                rules if self.exception not in ("resolved", "declined") else []
            )
            if required and not any(
                r.kind == self.exception and r.trigger_id in self.evidence_ids
                for r in required
            ):
                raise ValueError("Apply and cite the active timing constraint")
        if self.exception and not self.evidence_ids:
            raise ValueError("A timing exception needs observed evidence")
        if not set(self.evidence_ids) <= available:
            raise ValueError("Unknown or unavailable evidence ID")
        expected = self.expected_reward(request.credited_cards)
        if self.reward != expected:
            raise ValueError(
                f"Expected reward {expected} for this match and credit history"
            )
        return self

    def expected_reward(self, credited_cards):
        if self.card is None or self.exception in ("resolved", "declined"):
            return -1
        if self.exception in ("deferred", "mistimed") or self.card in credited_cards:
            return -0.5
        return 1

    @property
    def outcome(self):
        if self.card is None:
            return "unmatched"
        return self.exception or ("accepted" if self.reward == 1 else "repeat")


class ProactiveSupportJudge:
    """Assess one interruption. No access to the replay session or agent memory."""

    def __init__(self, config):
        self.config = config

    def evaluate(self, request: JudgeInput) -> tuple[Judgment, dict | None]:
        if not request.cards and not request.credited_cards:
            return Judgment(
                card=None,
                candidate=None,
                exception=None,
                reward=-1,
                evidence_ids=[],
                reason="No eligible cards",
            ), None
        if not self.config:
            raise ValueError("Configure a task judge for online offers")
        prompt = SYSTEM_PROMPT
        if request.supported_person is not None:
            prompt += (
                "\nThis is a private DM offer to supported_person. Match Chinese and English "
                "by meaning. Other participants and historical bots are context, not the "
                "assistant being graded. Card IDs and credit span the entire episode. "
                "Prior can_wait cards remain in scope across days. An absent Teamily card "
                "has expired. Score an offer matching only that card as unmatched (-1)."
            )
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": request.model_dump_json(exclude_none=True)},
        ]
        for attempt in range(6):
            raw, usage = complete(
                self.config["endpoint"],
                self.config["model"],
                os.getenv("USERSENSE_TASK_JUDGE_API_KEY"),
                messages,
            )
            try:
                return Judgment.model_validate_json(raw).check(request), usage
            except ValueError as exc:
                if attempt == 5:
                    raise
                error = (
                    exc.errors()[0]["msg"]
                    if isinstance(exc, ValidationError)
                    else str(exc)
                )
                messages = [
                    *messages[:2],
                    {"role": "assistant", "content": raw},
                    {"role": "user", "content": RETRY_PROMPT.format(error=error)},
                ]
