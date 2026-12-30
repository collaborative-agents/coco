"""Personalized review uses only public proposals and own involvement."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))

from pooled_agent import Detection
from pooled_review import prepare


class ReviewTest(unittest.TestCase):
    policy = dict(
        person="A",
        knowledge={"guide": {"personal": {"A": "A only", "B": "B only"}}},
        distinctions="context",
    )

    def sample(self, author, fit):
        det = Detection.model_validate(
            {
                "candidates": [
                    dict(
                        evidence="current",
                        task="Draft a checklist",
                        confidence=5,
                        fit={"A": fit},
                    )
                ]
            }
        )
        return prepare(
            dict(recent=[], current=[["today", "group", author, "message", None, []]]),
            det,
            self.policy,
        )

    def test_inactive_and_low_relevance(self):
        self.assertIsNone(self.sample("B", 2))

    def test_can_recover_unproposed_need(self):
        ctx = self.sample("A", 1)
        self.assertEqual(ctx["leads"], [])
        self.assertEqual(ctx["guide"], "A only")

    def test_role_evidence_without_speaking(self):
        ctx = self.sample("B", 4)
        self.assertEqual(len(ctx["leads"]), 1)
