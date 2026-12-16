"""Check the wire distinctions used by workflow scoring and preference feedback."""

import unittest

from pydantic import ValidationError
from usersense.models.events import PreferenceExample
from usersense.models.replies import Prediction
from usersense.models.results import CaseResult


class ModelTest(unittest.TestCase):
    def test_workflow_omission_null_and_reuse_round_trip(self):
        base = {"type": "prediction", "trigger_id": "window", "support": []}
        known = set()
        for fields in (
            {},
            {"workflow": None},
            {"workflow": {"id": "w", "goal": "Write"}},
            {"workflow": {"id": "w"}},
        ):
            message = base | fields
            prediction = Prediction.model_validate(message)
            prediction.register_workflow(known)
            self.assertEqual(prediction.model_dump(exclude_unset=True), message)
        self.assertEqual(known, {"w"})

    def test_preference_fields_remain_strict(self):
        example = {
            "id": "x",
            "trigger_ids": ["w"],
            "feedback": "Reject",
        }
        self.assertEqual(
            PreferenceExample.model_validate(example).model_dump(), example
        )
        for invalid in (
            {"worth_raising": True},
            {"feedback": "yes"},
            {"candidate_tasks": ["private"]},
            {"urgency": None},
            {"trigger_ids": ["w", "w"]},
            {"extra": 1},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                PreferenceExample.model_validate(example | invalid)

    def test_result_counts_depend_on_track_and_status(self):
        case = {
            "case_id": "c",
            "track": "workflow",
            "trigger_ids": ["w"],
            "status": "scored",
            "counts": {"correct_ms": 1, "eligible_ms": 2},
            "reason": None,
        }
        CaseResult.model_validate(case)
        for invalid in (
            {"track": "qa"},
            {"status": "excluded"},
            {"counts": {"correct_ms": 1}},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                CaseResult.model_validate(case | invalid)
