"""Events the evaluator sends to an agent during one replay."""

from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, TypeAdapter, model_validator
from pydantic.experimental.missing_sentinel import MISSING

from .base import MessageModel, Names, NonnegativeInt, Text, Urgency, VersionOne


class Start(MessageModel):
    type: Literal["start"]
    version: VersionOne
    id: Text
    modalities: Names


class Trigger(MessageModel):
    type: Literal["trigger"]
    id: Text
    source: Text
    day: Text
    at_ms: NonnegativeInt
    day_start_offset_ms: NonnegativeInt


class ActivityPayload(MessageModel):
    boundary: Literal[
        "first_activity",
        "context_change",
        "incoming_message",
        "activity_pause",
        "capture_end",
        "support_window",
    ]
    start_ms: NonnegativeInt
    activity: Annotated[dict[str, JsonValue], Field(min_length=1)]
    start_ns: NonnegativeInt | MISSING = MISSING
    end_ns: NonnegativeInt | MISSING = MISSING

    @model_validator(mode="after")
    def require_window_bounds(self) -> Self:
        if self.boundary == "support_window" and (
            self.start_ns is MISSING or self.end_ns is MISSING
        ):
            raise ValueError("Support windows require start_ns and end_ns")
        return self


class Activity(Trigger):
    kind: Literal["activity"]
    payload: ActivityPayload


class ReviewedTask(MessageModel):
    text: Text
    accepted: bool


class PreferenceExample(MessageModel):
    id: Text
    day: Text
    at_ms: NonnegativeInt
    trigger_ids: Names
    worth_raising: bool
    tasks: Annotated[list[ReviewedTask], Field(max_length=3)] | MISSING = MISSING
    raise_window_ms: (
        Annotated[list[NonnegativeInt], Field(min_length=2, max_length=2)] | MISSING
    ) = MISSING
    candidate_tasks: list[Text] | MISSING = MISSING
    urgency: Urgency | MISSING = MISSING


class FeedbackPayload(MessageModel):
    examples: Annotated[list[PreferenceExample], Field(min_length=1)]


class PreferenceFeedback(Trigger):
    kind: Literal["preference_feedback"]
    payload: FeedbackPayload


class QuestionPayload(MessageModel):
    prompt: Text
    fields: Names


class Question(Trigger):
    kind: Literal["question"]
    payload: QuestionPayload


ReplayEvent = (
    Start
    | Annotated[Activity | PreferenceFeedback | Question, Field(discriminator="kind")]
)
replay_event = TypeAdapter(ReplayEvent)
