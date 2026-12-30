import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
from manager_verify import Draft, Review, decide, priority, rank


class VerifiedManagerTests(unittest.TestCase):
    def setUp(self):
        self.payload = dict(
            current=[dict(channel="a"), dict(channel="b")],
            candidates=[dict(channel="a"), dict(channel="b")],
        )
        self.draft = Draft(choice=2, reason="new blocker", task="draft")
        self.trace = Mock()

    def review(self, verdict, source=2):
        return Review(verdict=verdict, source=source, confidence=3, reason="check")

    def test_repair_must_be_reverified(self):
        corrected = Draft(choice=1, reason="fixed", task="corrected")
        call = Mock(
            side_effect=[
                self.draft,
                self.review("revise"),
                corrected,
                self.review("approve"),
            ]
        )
        chosen, task, confidence = decide(self.payload, call, self.trace)
        self.assertEqual((chosen["channel"], task, confidence), ("b", "corrected", 3))
        self.assertEqual(
            call.call_args_list[2].args[1]["candidates"],
            [self.payload["candidates"][1]],
        )
        self.assertEqual(call.call_args_list[3].args[1]["task"], "corrected")
        self.assertEqual(call.call_args_list[2].args[1]["unsent_text"], "draft")
        self.assertEqual(
            [c.args[0] for c in self.trace.call_args_list],
            ["draft", "review", "revision", "review"],
        )

    def test_suppress_bad_evidence_and_rejection(self):
        for review in (self.review("reject"), self.review("approve", 1)):
            self.assertIsNone(
                decide(self.payload, Mock(side_effect=[self.draft, review]), self.trace)
            )

    def test_no_infinite_rewrites(self):
        again = self.review("revise")
        call = Mock(
            side_effect=[
                self.draft,
                again,
                Draft(choice=1, task="fixed", reason="revised"),
                again,
            ]
        )
        self.assertIsNone(decide(self.payload, call, self.trace))
        self.assertEqual(call.call_count, 4)

    def test_wait(self):
        call = Mock(return_value=Draft(choice=0, reason="in progress"))
        self.assertIsNone(decide(self.payload, call, self.trace))
        self.assertEqual(call.call_count, 1)
        self.assertIsNone(decide(dict(candidates=[]), call, self.trace))
        self.assertEqual(call.call_count, 1)

    def test_selection_prioritizes_live_decision(self):
        def entry(kind, issue, state="open"):
            return SimpleNamespace(
                kind=kind,
                state=state,
                issue=issue,
                evidence="current",
                source=1,
                owner="a",
            )

        routine = entry("assignment", "ordinary change")
        closed = entry("conflict", "deployment decision", "resolved")
        self.assertEqual(priority(routine, "Manager A", True), 0)
        items = [
            entry("question", "why did it fail"),
            closed,
            entry("conflict", "deployment decision"),
            routine,
        ]
        activity = dict(supported_person="Manager A", events=[])
        result = rank(
            activity,
            activity,
            SimpleNamespace(updates=items),
            [dict(channel="a", author="Manager A")],
            [1, 2, 3, 4],
        )
        self.assertEqual([r["item"] for r in result], [3, 1])

    def test_ranking_explicit_work_above_incidental_metric(self):
        from unittest.mock import patch

        update = SimpleNamespace(
            kind="question",
            state="open",
            issue="What was CPU cost?",
            evidence="asked",
            source=1,
            owner="a",
        )
        msgs = [dict(author="Manager A", channel="team")]
        with patch("manager_verify.refine", return_value=[("team", "Weekly review")]):
            choices = rank({}, {}, SimpleNamespace(updates=[update]), msgs, [1])
        self.assertEqual(choices[0]["need"], "Weekly review")
