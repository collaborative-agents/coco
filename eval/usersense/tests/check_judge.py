"""Exercise the judge boundary without a provider or participant data."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from usersense.data.opportunities import build_cards, reviewed_cards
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

    def test_configured_judge_requires_model(self):
        for config in ({"endpoint": "stub"}, {"endpoint": "stub", "model": " "}):
            with self.assertRaisesRegex(ValueError, "requires a model"):
                prepare(SUBJECT, "day-1", task_judge=config)

    def test_linked_reviews_use_latest_observed_preference(self):
        windows = {
            key: {
                "session_id": "s",
                "final_need_support": "yes",
                "workflow_id": "w",
                "issue": "Backup",
                "again_because": None,
                "urgency": "now",
            }
            for key in ["guide", "call"]
        }
        first = {
            "done": True,
            "worth_raising": "yes",
            "tasks": ["Draft notes"],
            "tasks_no": [],
            "urgency_choice": "can_wait",
            "delivery": {
                "annotator": "At the next work switch",
                "labeler": "hidden default",
                "wanted_at_s": 3.5,
                "rule_at_s": 3.0,
                "wanted_edited": True,
                "proactivity": "medium",
            },
        }
        second = {
            **first,
            "same_raising_as": "guide",
            "urgency_choice": "now",
            "delivery": {"annotator": "Now", "wanted_at_s": 5.0},
        }
        (card,) = reviewed_cards(
            windows, {"session": "s", "windows": {"guide": first, "call": second}}
        )
        before = JudgeCard.from_card(card, {})
        self.assertIsNone(before.preferred_delivery)
        self.assertIsNone(before.urgency)
        current = JudgeCard.from_card(card, {"guide": "first"})
        self.assertEqual(current.urgency, "can_wait")
        self.assertEqual(
            current.preferred_delivery.model_dump(),
            {
                "anchor": "guide",
                "condition": "At the next work switch",
                "wanted_at_s": 3.5,
                "rule_at_s": 3.0,
                "wanted_edited": True,
                "proactivity": "medium",
            },
        )
        later = JudgeCard.from_card(card, {"guide": "first", "call": "second"})
        self.assertEqual(later.urgency, "now")
        self.assertEqual(later.preferred_delivery.wanted_at_s, 5.0)

    def test_rejection_outlives_activity_excerpt(self):
        first, last = self.case["windows"]
        self.case["windows"] = [first]
        predictions = [self.offers[0]]
        for i in range(10):
            point = deepcopy(first)
            tid = f"demo/day-1/silent-{i}"
            point["event"]["id"] = tid
            point["event"]["payload"]["end_ns"] += i + 1
            self.case["windows"].append(point)
            predictions.append({"trigger_id": tid, "support": []})
        self.case["windows"].append(last)
        predictions.append(self.offers[1])
        predictions[0]["support"][0]["tasks"] = ["Order lunch"]
        unmatched = response(card=None, candidate=None, reward=-1, reason="Unrelated")
        with patch(
            "usersense.metrics.judge.complete", side_effect=[unmatched, response()]
        ) as complete:
            for prediction in predictions:
                self.evaluator.evaluate(prediction)
            self.assertEqual(complete.call_count, 2)
            data = json.loads(complete.call_args.args[3][1]["content"])
        self.assertEqual(len(data["activity"]), 10)
        self.assertNotIn(
            first["event"]["id"], [a["trigger_id"] for a in data["activity"]]
        )
        self.assertEqual(
            data["interaction_history"],
            [
                {
                    "day": "day-1",
                    "trigger_id": first["event"]["id"],
                    "end_ns": first["event"]["payload"]["end_ns"],
                    "offer": ["Order lunch"],
                    "outcome": "unmatched",
                    "reward": -1,
                    "feedback": "Reject",
                    "reason": "Unrelated",
                }
            ],
        )

    def test_mistimed_then_accepted_at_later_transition(self):
        self.cards[0]["delivery_by_anchor"] = {
            "guide": {
                "urgency": "can_wait",
                "condition": "At the next work switch",
                "wanted_at_s": 2.5,
                "wanted_edited": False,
            }
        }
        self.case["windows"][0]["observation"] = "Still typing in the same document"
        self.case["windows"][1]["observation"] = "Switches to the calendar"
        early = response(
            reward=-0.5,
            exception="mistimed",
            evidence_ids=[self.offers[0]["trigger_id"]],
            reason="Requested a work switch and still editing continuously",
        )
        with patch(
            "usersense.metrics.judge.complete", side_effect=[early, response()]
        ) as complete:
            rows = [self.evaluator.evaluate(p) for p in self.offers]
            second = json.loads(complete.call_args_list[1].args[3][1]["content"])
            self.assertEqual(
                second["cards"][0]["preferred_delivery"]["wanted_at_s"], 2.5
            )
            self.assertEqual(second["cards"][0]["urgency"], "can_wait")
            self.assertEqual(second["credited_cards"], [])
            (prior,) = second["interaction_history"]
            self.assertEqual(prior["outcome"], "mistimed")
            self.assertEqual(prior["reason"], rows[0]["match"]["reason"])
            self.assertEqual(prior["matched_card"], 1)
            self.assertEqual([r["feedback"] for r in rows], ["Reject", "Accept"])
            self.assertEqual([r["outcome"] for r in rows], ["mistimed", "accepted"])
            self.assertEqual(grade(self.case, rows)[0]["reward"], 0.5)
            self.assertEqual(complete.call_count, 2)
        rows[0]["match"]["evidence_ids"] = []
        with self.assertRaisesRegex(ValueError, "current observation"):
            grade(self.case, rows)

    def test_current_or_previous_can_wait_only(self):
        base = self.cards[0]
        self.cards[:] = [
            dict(base, card=1, anchors=["call"], urgency="can_wait"),
            dict(base, card=2, anchors=["guide"], urgency="now"),
            dict(base, card=3, anchors=["guide", "call"], urgency="now"),
            dict(base, card=4, anchors=["guide"], urgency="can_wait"),
        ]
        with patch(
            "usersense.metrics.judge.complete",
            side_effect=[
                response(card=1),
                response(card=3),
                response(card=2),
                response(card=4),
            ],
        ) as complete:
            rows = [self.evaluator.evaluate(p) for p in self.offers]
            first, _, second, _ = [
                json.loads(c.args[3][1]["content"]) for c in complete.call_args_list
            ]
        self.assertEqual([c["card"] for c in first["cards"]], [2, 3, 4])
        self.assertEqual(first["cards"][1]["anchors"], ["guide"])
        self.assertEqual([c["card"] for c in second["cards"]], [1, 3, 4])
        self.assertEqual(grade(self.case, rows)[0]["reward"], 2)
        rows[1]["match"]["card"] = 2
        with self.assertRaisesRegex(ValueError, "ineligible"):
            grade(self.case, rows)

    def test_expired_credit_only_allows_repeat(self):
        self.cards[0]["urgency"] = "now"
        with patch(
            "usersense.metrics.judge.complete",
            side_effect=[
                response(),
                response(),
                response(candidate=2, reward=-0.5),
                response(reward=-0.5),
            ],
        ) as complete:
            rows = [self.evaluator.evaluate(p) for p in self.offers]
            self.assertEqual(complete.call_count, 4)
            self.assertEqual(
                json.loads(complete.call_args.args[3][1]["content"])["cards"], []
            )
        self.assertEqual(rows[1]["outcome"], "repeat")
        self.assertEqual(grade(self.case, rows)[0]["reward"], 0.5)

    def test_unseen_goal_cannot_be_predicted_early(self):
        self.cards[0]["anchors"] = ["call"]
        with patch("usersense.metrics.judge.complete") as complete:
            row = self.evaluator.evaluate(self.offers[0])
            complete.assert_not_called()
        self.assertEqual(row["reward"], -1)
        self.assertEqual(self.evaluator.raised["day-1"], set())

    def test_urgency_or_default_timestamp_alone_cannot_penalize(self):
        self.cards[0]["anchors"] = ["guide", "call"]
        for urgency in ["now", "can_wait"]:
            with self.subTest(urgency=urgency):
                evaluator = SupportEvaluator(self.case)
                self.cards[0]["delivery_by_anchor"] = {
                    "guide": {
                        "urgency": urgency,
                        "wanted_at_s": 2.0,
                        "wanted_edited": False,
                    }
                }
                evaluator.evaluate({**self.offers[0], "support": []})
                late = response(
                    reward=-0.5,
                    exception="mistimed",
                    evidence_ids=[self.offers[1]["trigger_id"]],
                )
                with patch(
                    "usersense.metrics.judge.complete", side_effect=[late, response()]
                ) as complete:
                    row = evaluator.evaluate(self.offers[1])
                    self.assertEqual(complete.call_count, 2)
                    self.assertEqual(row["reward"], 1)
                    self.assertEqual(row["feedback"], "Accept")

    def test_rubric_and_causal_context(self):
        with tempfile.TemporaryDirectory() as directory:
            labels = Path(directory)
            steps = SUBJECT / "label/day-1/labels/need_support_steps.jsonl"
            (labels / steps.name).write_bytes(steps.read_bytes())
            op = {
                "windows": ["guide"],
                "urgency": "can_wait",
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
                set(data),
                {"offer", "activity", "interaction_history", "cards", "credited_cards"},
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
            self.assertEqual(data["interaction_history"], [])
            (previous,) = json.loads(second[1]["content"])["interaction_history"]
            self.assertEqual(
                json.loads(retry[1]["content"])["interaction_history"], [previous]
            )
            self.assertEqual(previous["feedback"], "Accept")
            self.assertEqual(previous["offer"], data["offer"])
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
