"""Check reviewed cards, semantic matching, binary feedback and repeat credit."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from usersense.data.opportunities import reviewed_cards
from usersense.data.trajectory import prepare
from usersense.metrics.proactive_support import score
from usersense.metrics.report import grade
from usersense.metrics.task_match import Match, judge
from usersense.replay import Session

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
        raised = set()
        m = Match(card=1, candidate=1, reason="same goal", exception=None)
        for exception, reward in [
            ("resolved", -1),
            ("declined", -1),
            ("deferred", -0.5),
            (None, 1),
            (None, -0.5),
            ("resolved", -1),
        ]:
            m.exception = exception
            self.assertEqual(score(m, raised), reward)
        self.assertEqual(raised, {1})
        m.card = None
        with self.assertRaises(ValueError):
            m.check([])
        m.candidate = None
        m.exception = None
        self.assertEqual(score(m.check([]), raised), -1)

    def test_feedback_order_and_regrading(self):
        case, events = prepare(DATA / "demo", task_judge={"model": "fake"})
        start = {"type": "start", "version": 2, "id": "s"}
        session = Session([start, *events], case)
        session.submit({"type": "ready", "in_reply_to": "s"})
        match = Match(card=1, candidate=1, exception=None, reason="private assessment")
        with patch(
            "usersense.metrics.proactive_support.judge", return_value=(match, {})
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
            rewards, report = grade(case, session.rows)
            self.assertEqual(call.call_count, 3)
        self.assertEqual(rewards["reward"], 1.5)
        self.assertEqual(rewards["coverage"], 1)
        self.assertEqual(
            report["proactive_support"]["counts"], {"accepted": 2, "repeat": 1}
        )
        session.rows[1]["reward"] = 1
        with self.assertRaisesRegex(ValueError, "Inconsistent ledger"):
            grade(case, session.rows)

    def test_invalid_judge_format_requires_valid_match(self):
        config = {"endpoint": "https://unused", "model": "test"}
        invalid = {"card": None, "candidate": 1, "exception": None, "reason": "invalid"}
        valid = {**invalid, "candidate": None}
        with patch(
            "usersense.metrics.task_match.complete",
            side_effect=[(json.dumps(invalid), {})] * 3 + [(json.dumps(valid), {})],
        ) as call:
            match, _ = judge(config, [], {})
            self.assertIsNone(match.card)
            self.assertEqual(call.call_count, 4)

    def test_silence_does_not_consume_credit(self):
        case, events = prepare(DATA / "demo", "day-1", task_judge={"model": "fake"})
        session = Session([{"type": "start", "version": 2, "id": "s"}, *events], case)
        session.submit({"type": "ready", "in_reply_to": "s"})
        with patch(
            "usersense.metrics.proactive_support.judge",
            return_value=(
                Match(card=1, candidate=1, reason="match", exception=None),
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
        _, report = grade(case, session.rows)
        self.assertEqual(
            report["proactive_support"]["accepted_offsets"][0]["offset_seconds"], 1
        )
        self.assertEqual(report["proactive_support"]["reward"], 1)
