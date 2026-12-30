"""Check causal example selection and final review."""

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
import example_gate


class ExampleGate(unittest.TestCase):
    bank = [
        {"id": "first", "accepted": "Prepare invoice"},
        {"id": "middle", "rejected": "Follow up"},
        {"id": "last", "accepted": "Reconcile amounts"},
    ]
    offer = json.dumps(
        dict(
            action="offer",
            summary="Assess charge",
            urgency="now",
            workflow=None,
            tasks=["Reconcile invoice"],
        )
    )

    def test_exclude_current_and_future(self):
        self.assertEqual(
            example_gate.examples(self.bank, "middle"),
            dict(accepted=["Prepare invoice"], rejected=[]),
        )

    def test_second_half_uses_all_training_examples(self):
        self.assertEqual(
            example_gate.examples(self.bank, "test"),
            dict(
                accepted=["Prepare invoice", "Reconcile amounts"],
                rejected=["Follow up"],
            ),
        )

    def propose(self, tid):
        return example_gate.check(
            lambda *_: (self.offer, {"total_tokens": 15}),
            self.bank,
            "model",
            "draft",
            {"current": {"event": {"id": tid}}},
            [],
            [],
        )

    @patch.object(example_gate, "call")
    def test_cold_start(self, review):
        self.assertEqual(self.propose("first")[0], self.offer)
        review.assert_not_called()

    @patch.object(example_gate, "call")
    def test_veto_and_usage(self, review):
        review.return_value = ('{"approve":"false"}', {"total_tokens": 10})
        raw, usage = self.propose("test")
        self.assertEqual(
            example_gate.observer.DECISION.validate_json(raw).action, "silent"
        )
        self.assertEqual(usage["total_tokens"], 25)

    @patch.object(example_gate, "call")
    def test_approve_keeps_original_text(self, review):
        review.return_value = ('{"approve":true}', {})
        self.assertEqual(self.propose("test")[0], self.offer)
