"""Versioned scoring results for workflow, support, and user-modeling cases."""

from typing import Literal, Self

from pydantic import model_validator

from .base import MessageModel, NonnegativeInt, Text, VersionOne


class CaseResult(MessageModel):
    case_id: Text
    track: Literal["workflow", "support", "qa"]
    status: Literal["scored", "excluded", "error"]
    trigger_ids: list[Text]
    counts: dict[str, NonnegativeInt]
    reason: Text | None

    @model_validator(mode="after")
    def check_counts(self) -> Self:
        if self.status == "scored":
            keys = {
                "workflow": {"correct_ms", "eligible_ms"},
                "support": {"tp", "fp", "fn", "top_task_correct"},
                "qa": {
                    "correct_fields",
                    "required_fields",
                    "correct_questions",
                    "questions",
                },
            }
            if self.counts.keys() != keys[self.track]:
                raise ValueError(f"Invalid counts for {self.track}")
        elif self.counts or self.reason is None:
            raise ValueError(
                "Excluded and failed cases require empty counts and a reason"
            )
        return self


class ResultError(MessageModel):
    code: Literal[
        "timeout", "invalid_output", "worker_exit", "replay_error", "scorer_error"
    ]
    message: Text


class Result(MessageModel):
    type: Literal["result"]
    version: VersionOne
    instance_id: Text
    scorer_revision: Text
    cases: list[CaseResult]
    error: ResultError | None
