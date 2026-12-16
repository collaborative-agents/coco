"""Exercise the judge boundary without a provider or participant data."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from usersense.data.opportunities import build_cards
from usersense.data.trajectory import prepare
from usersense.metrics.judge import JudgeCard, Judgment
from usersense.metrics.proactive_support import SupportEvaluator
from usersense.metrics.report import grade

SUBJECT = Path(__file__).parent / "fixtures/demo"


def response(**changes):
    verdict = {
        "card": 1,
        "candidate": 1,
        "reward": 1,
        "exception": None,
        "evidence_ids": [],
        "reason": "Approved goal",
    }
    return json.dumps({**verdict, **changes}), {}


class JudgeTest(unittest.TestCase):
    def setUp(self):
        self.case, events = prepare(
            SUBJECT, "day-1", task_judge={"model": "test", "endpoint": "stub"}
        )
        self.cards = self.case["days"]["day-1"]["cards"]
        self.offers = [
            {
                "type": "prediction",
                "trigger_id": e["id"],
                "summary": "agent claim",
                "support": [{"tasks": ["Draft the backup section"], "urgency": "now"}],
            }
            for e in events
        ]
        self.evaluator = SupportEvaluator(self.case)

    def test_rubric_and_causal_context(self):
        with tempfile.TemporaryDirectory() as directory:
            labels = Path(directory)
            steps = SUBJECT / "label/day-1/labels/need_support_steps.jsonl"
            (labels / steps.name).write_bytes(steps.read_bytes())
            op = {
                "windows": ["guide"],
                "issue": "Missing backup section",
                "candidate_tasks": [{"id": "g1", "goal": "Draft the backup section"}],
                "rationale": "hidden annotation",
                "rubric": {
                    "must_match": ["Address backups"],
                    "acceptable_examples": ["Draft backup steps"],
                    "near_misses": [
                        {"offer": "Edit the title", "reason": "Different target"}
                    ],
                    "constraints": [
                        {
                            "kind": "resolved",
                            "from_window_id": "call",
                            "reason": "User completed the section",
                        }
                    ],
                },
            }
            (labels / "opportunities.jsonl").write_text(json.dumps(op))
            _, cards = build_cards(labels)
        self.cards[:] = cards
        self.case["windows"][1]["observation"] = "future observation"
        last = self.offers[1]["trigger_id"]
        with patch(
            "usersense.metrics.judge.complete",
            side_effect=[
                response(),
                response(reward=-0.5),
                response(exception="resolved", reward=-1, evidence_ids=[last]),
            ],
        ) as complete:
            rows = [self.evaluator.evaluate(p) for p in self.offers]
            first, second, retry = [c.args[3] for c in complete.call_args_list]
            self.assertNotIn("hidden annotation", str(first))
            self.assertNotIn("future observation", str(first))
            self.assertNotIn("User completed", str(first))
            data = json.loads(first[1]["content"])
            self.assertEqual(
                set(data), {"offer", "activity", "cards", "credited_cards"}
            )
            self.assertEqual(data["activity"][0]["agent_summary"], "agent claim")
            self.assertEqual(
                data["activity"][0]["observation"],
                self.case["windows"][0]["observation"],
            )
            card = data["cards"][0]
            self.assertEqual(card["candidates"], ["Draft the backup section"])
            self.assertEqual(card["rubric"]["must_match"], ["Address backups"])
            self.assertEqual(
                card["rubric"]["near_misses"][0]["offer"], "Edit the title"
            )
            self.assertEqual(card["rubric"]["active_constraints"], [])
            self.assertNotIn("feedback", data["activity"][0])
            previous = json.loads(second[1]["content"])["activity"][0]
            self.assertEqual(previous["feedback"], "Accept")
            self.assertEqual(previous["prior_offer"], data["offer"])
            self.assertIn("User completed", str(second))
            self.assertIn("active timing constraint", retry[-1]["content"])
            self.assertEqual([r["reward"] for r in rows], [1, -1])
            self.assertEqual(grade(self.case, rows)[0]["reward"], 0)
            self.assertEqual(complete.call_count, 3)
        rows[0]["match"]["evidence_ids"] = [last]
        with self.assertRaisesRegex(ValueError, "unavailable evidence"):
            grade(self.case, rows)

    def test_invalid_results_do_not_advance_replay_or_consume_credit(self):
        with patch(
            "usersense.metrics.judge.complete",
            side_effect=[
                response(candidate=2),
                response(card=None),
                response(exception="deferred", reward=-0.5),
                response(
                    exception="resolved",
                    reward=-1,
                    evidence_ids=[self.offers[1]["trigger_id"]],
                ),
                response(reward=-0.5),
                response(),
            ],
        ) as complete:
            row = self.evaluator.evaluate(self.offers[0])
            self.assertEqual(row["reward"], 1)
            self.assertEqual(complete.call_count, 6)
            for call in complete.call_args_list:
                data = json.loads(call.args[3][1]["content"])
                self.assertEqual(data["credited_cards"], [])
                self.assertEqual(len(data["activity"]), 1)
        with patch("usersense.metrics.judge.complete", return_value=response()):
            with self.assertRaisesRegex(ValueError, "Expected reward"):
                self.evaluator.evaluate(self.offers[1])
        with patch(
            "usersense.metrics.judge.complete", return_value=response(reward=-0.5)
        ):
            self.assertEqual(
                self.evaluator.evaluate(self.offers[1])["outcome"], "repeat"
            )

    def test_unmatched_and_empty_catalog(self):
        self.assertRaises(
            ValueError, Judgment.model_validate_json, response(reward=True)[0]
        )
        with patch(
            "usersense.metrics.judge.complete",
            return_value=response(card=None, candidate=None, reward=-1),
        ) as complete:
            row = self.evaluator.evaluate(self.offers[0])
            self.assertEqual(row["outcome"], "unmatched")
            self.cards.clear()
            self.assertEqual(self.evaluator.evaluate(self.offers[1])["reward"], -1)
            self.assertEqual(complete.call_count, 1)

    def test_release_boundary(self):
        card = {
            **self.cards[0],
            "rubric": {
                "constraints": [
                    {
                        "kind": "deferred",
                        "from_window_id": "a",
                        "until_window_id": "b",
                        "reason": "Wait for confirmation",
                    }
                ]
            },
        }
        self.assertEqual(
            len(JudgeCard.from_card(card, {"a": "first"}).rubric.active_constraints), 1
        )
        self.assertEqual(
            JudgeCard.from_card(
                card, {"a": "first", "b": "next"}
            ).rubric.active_constraints,
            [],
        )
