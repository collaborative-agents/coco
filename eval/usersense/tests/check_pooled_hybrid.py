"""Verify specialist and shared detection are connected correctly."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
import pooled_hybrid as hybrid


class Specialist:
    def context(self, seq, app):
        return {
            "possible_actions": [
                ["channel", "Specific task: Draft" if seq == 1 else "General"]
            ]
        }

    def instruction(self):
        return "Draft"


class HybridTest(unittest.TestCase):
    def setUp(self):
        self.policy = hybrid.combine(Specialist, {"person": "Ops B"}, Path("."))()
        self.policy.model = "model"

    def test_specific_path(self):
        self.assertIn("possible_actions", self.policy.context(1))
        self.assertEqual(self.policy.instruction(), "Draft")

    @patch.object(hybrid.Pooled, "context", return_value={"input": {}})
    @patch.object(hybrid, "evidence")
    def test_novel_requires_corroboration(self, lookup, payload):
        lookup.return_value = []
        self.assertIsNone(self.policy.context(2))
        lookup.return_value = ["Material task"]
        self.assertEqual(self.policy.context(2)["group_evidence"], ["Material task"])
        self.assertIn(hybrid.CHECK, self.policy.instruction())

    @patch.object(hybrid, "review", return_value=SimpleNamespace(level="skip"))
    @patch.object(hybrid, "detect")
    def test_other_role_ignored(self, detect, review):
        detect.return_value = SimpleNamespace(
            candidates=[SimpleNamespace(fit={"B": 5}, confidence=5, task="Other task")]
        )
        self.assertFalse(hybrid.evidence({}, {"person": "A"}, Path("."), "model"))
