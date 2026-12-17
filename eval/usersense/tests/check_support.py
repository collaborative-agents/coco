"""Check reviewed cards, semantic matching, binary feedback and repeat credit."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from usersense.data.opportunities import reviewed_cards
from usersense.data.trajectory import prepare
from usersense.env import UserSenseEnv
from usersense.metrics.judge import Judgment
from usersense.metrics.proactive_support import SupportEvaluator
from usersense.metrics.report import grade
from usersense.protocol import AgentSession

DATA = Path(__file__).parent / "fixtures"


class SupportTest(unittest.TestCase):
    def test_reviewed_goals(self):
        windows = {
            key: {
                "session_id": "demo",
                "final_need_support": "yes",
                "workflow_id": "writing",
                "issue": "edit draft",
                "candidate_tasks": ["unreviewed suggestion"],
                "again_because": None,
            }
            for key in ("a", "b", "c", "d")
        }
        yes = {
            "done": True,
            "worth_raising": "yes",
            "urgency_choice": "now",
            "tasks": ["check references", "excluded"],
            "tasks_no": ["excluded"],
        }
        reviews = {
            "a": yes,
            "b": {**yes, "same_raising_as": "a"},
            "c": {**yes, "worth_raising": "no"},
            "d": {**yes, "tasks": ["fix typos"]},
        }
        data = {"session": "demo", "windows": reviews}
        cards = reviewed_cards(windows, data)
        self.assertEqual([c["anchors"] for c in cards], [["a", "b"], ["d"]])
        self.assertEqual(
            [c["candidates"] for c in cards], [["check references"], ["fix typos"]]
        )
        with self.assertRaises(ValueError):
            reviewed_cards(windows, {**data, "session": "wrong"})
        reviews["b"]["same_raising_as"] = "c"
        with self.assertRaises(ValueError):
            reviewed_cards(windows, data)
        del reviews["b"]
        with self.assertRaises(ValueError):
            reviewed_cards(windows, data)

    def test_scoring(self):
        def respond(endpoint, model, key, messages):
            return json.dumps(next(results)), {}

        for exception, reward in [
            ("resolved", -1),
            ("declined", -1),
            ("deferred", -0.5),
            (None, 1),
        ]:
            with self.subTest(exception=exception):
                case, events = prepare(
                    DATA / "demo",
                    "day-1",
                    task_judge={"model": "fake", "endpoint": "stub"},
                )
                evaluator = SupportEvaluator(case)
                results = iter(
                    [
                        {
                            "card": 1,
                            "candidate": 1,
                            "exception": exception,
                            "reason": "prior state",
                            "reward": reward,
                            "evidence_ids": [events[0]["id"]],
                        },
                        {
                            "card": 1,
                            "candidate": 1,
                            "exception": None,
                            "reason": "eligible or repeat",
                            "reward": -0.5 if reward == 1 else 1,
                            "evidence_ids": [],
                        },
                    ]
                )
                with patch("usersense.metrics.judge.complete", side_effect=respond):
                    rows = [
                        evaluator.evaluate(
                            {
                                "type": "prediction",
                                "trigger_id": e["id"],
                                "support": [
                                    {"tasks": ["draft notes"], "urgency": "now"}
                                ],
                            }
                        )
                        for e in events
                    ]
                self.assertEqual(rows[0]["reward"], reward)
                self.assertEqual(
                    rows[1]["outcome"], "repeat" if reward == 1 else "accepted"
                )
                grade(case, rows)

    def test_feedback_order_and_regrading(self):
        case, events = prepare(DATA / "demo", task_judge={"model": "fake"})
        env = UserSenseEnv(case, events)
        session = AgentSession(env, case["profile"])
        session.submit({"type": "ready", "in_reply_to": "start-1"})

        def assess(request):
            return Judgment(
                card=1,
                candidate=1,
                exception=None,
                reason="private assessment",
                reward=-0.5 if request.credited_cards else 1,
                evidence_ids=[],
            ), {}

        with patch(
            "usersense.metrics.judge.ProactiveSupportJudge.evaluate", side_effect=assess
        ) as call:
            for i, event in enumerate(events):
                batch = session.submit(
                    {
                        "type": "prediction",
                        "trigger_id": event["id"],
                        "support": [
                            {"tasks": ["draft backup notes"], "urgency": "now"}
                        ],
                    }
                )
                example = batch["events"][0]["payload"]["examples"]
                tid = event["id"]
                self.assertEqual(
                    example,
                    [
                        {
                            "id": tid,
                            "trigger_ids": [tid],
                            "feedback": ["Accept", "Reject", "Accept"][i],
                        }
                    ],
                )
                self.assertNotIn("private assessment", json.dumps(batch))
                self.assertEqual(batch["done"], i == 2)
                if i < 2:
                    self.assertEqual(batch["events"][1], events[i + 1])
            rewards, report = env.evaluate_task_performance()
            self.assertEqual(call.call_count, 3)
            requests = [c.args[0] for c in call.call_args_list]
            self.assertEqual([len(r.interaction_history) for r in requests], [0, 1, 2])
            today = requests[-1]
            self.assertEqual(today.credited_cards, [])
            self.assertEqual(today.activity[-1].day, "day-2")
            self.assertEqual(
                [(i.day, i.outcome) for i in today.interaction_history],
                [("day-1", "accepted"), ("day-1", "repeat")],
            )
        self.assertEqual(rewards["reward"], 1.5)
        self.assertEqual(rewards["coverage"], 1)
        self.assertEqual(
            report["proactive_support"]["counts"], {"accepted": 2, "repeat": 1}
        )
        report["windows"][1]["reward"] = 1
        with self.assertRaisesRegex(ValueError, "Inconsistent ledger"):
            grade(case, report["windows"])

    def test_silence_does_not_consume_credit(self):
        case, events = prepare(DATA / "demo", "day-1", task_judge={"model": "fake"})
        env = UserSenseEnv(case, events)
        session = AgentSession(env, case["profile"])
        session.submit({"type": "ready", "in_reply_to": "start-1"})
        with patch(
            "usersense.metrics.judge.ProactiveSupportJudge.evaluate",
            return_value=(
                Judgment(
                    card=1,
                    candidate=1,
                    reason="match",
                    exception=None,
                    reward=1,
                    evidence_ids=[],
                ),
                {},
            ),
        ) as call:
            batch = session.submit(
                {"type": "prediction", "trigger_id": events[0]["id"], "support": []}
            )
            self.assertEqual(batch["events"], [events[1]])
            call.assert_not_called()
            session.submit(
                {
                    "type": "prediction",
                    "trigger_id": events[1]["id"],
                    "support": [{"tasks": ["draft notes"], "urgency": "can_wait"}],
                }
            )
        _, report = env.evaluate_task_performance()
        self.assertEqual(
            report["proactive_support"]["accepted_offsets"][0]["offset_seconds"], 1
        )
        self.assertEqual(report["proactive_support"]["reward"], 1)
