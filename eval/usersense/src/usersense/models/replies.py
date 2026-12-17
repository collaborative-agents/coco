"""Agent replies and checks that depend on the current replay session."""

from typing import Annotated, Literal

from pydantic import Field, ValidationError
from pydantic.experimental.missing_sentinel import MISSING

from .base import MessageModel, Text, Urgency


class AdapterError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Ready(MessageModel):
    type: Literal["ready"]
    in_reply_to: Text


class Workflow(MessageModel):
    id: Text
    goal: Text | MISSING = MISSING


class SupportOffer(MessageModel):
    tasks: Annotated[list[Text], Field(min_length=1, max_length=3)]
    urgency: Urgency


class OutputFailure(MessageModel):
    kind: Literal["invalid_output", "model_error"]
    attempts: Annotated[int, Field(ge=1)]
    step: Annotated[int, Field(ge=1)]
    last_request: Annotated[int, Field(ge=1)]


class Action(MessageModel):
    """One decision, independent of the JSONL transport."""

    # Omission continues the previous assignment. Explicit null clears it.
    workflow: Workflow | None | MISSING = MISSING
    summary: Text | MISSING = MISSING
    support: Annotated[list[SupportOffer], Field(max_length=1)]
    output_failure: OutputFailure | MISSING = MISSING

    def register_workflow(self, known: set[str]) -> None:
        if self.output_failure is not MISSING and (
            self.support or self.workflow is not None
        ):
            raise AdapterError(
                "invalid_output",
                "A failed output requires empty support and null workflow",
            )
        if isinstance(self.workflow, Workflow):
            workflow = self.workflow
            if workflow.id not in known and (
                workflow.goal is MISSING or not workflow.goal.strip()
            ):
                raise AdapterError(
                    "invalid_output", "A new workflow ID requires a goal"
                )
            known.add(workflow.id)


class Prediction(Action):
    type: Literal["prediction"]
    trigger_id: Text


class Answer(MessageModel):
    type: Literal["answer"]
    trigger_id: Text
    fields: dict[str, Text | None]


def validate_reply[T: (Ready, Prediction, Answer)](
    event_id: str, raw: object, expected: type[T]
) -> T:
    try:
        reply = expected.model_validate(raw)
    except ValidationError as exc:
        raise AdapterError(
            "invalid_output", f"Invalid {expected.__name__.lower()}: {exc}"
        ) from exc
    target = reply.in_reply_to if isinstance(reply, Ready) else reply.trigger_id
    if target != event_id:
        raise AdapterError("invalid_output", f"{reply.type} refers to the wrong event")
    return reply
