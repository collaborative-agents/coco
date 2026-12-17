"""Exercise the environment directly, with no wire handshake or subprocess."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError
from usersense.data.trajectory import prepare
from usersense.env import UserSenseEnv
from usersense.metrics.judge import Judgment
from usersense.models.replies import AdapterError

SUBJECT = Path(__file__).parent / "fixtures/demo"
SILENT = {"support": []}
OFFER = {"support": [{"tasks": ["Draft backup notes"], "urgency": "now"}]}


def judge(request):
    return Judgment(
        card=1,
        candidate=1,
        exception=None,
        evidence_ids=[],
        reason="private judgment",
        reward=-0.5 if request.credited_cards else 1,
    ), {}


class EnvironmentTest(unittest.TestCase):
    def setUp(self):
        self.case, self.events = prepare(SUBJECT, "day-1")

    def test_reset_restarts_credit_context_and_workflows(self):
        with (
            UserSenseEnv(self.case, self.events) as env,
            patch(
                "usersense.metrics.judge.ProactiveSupportJudge.evaluate",
                side_effect=judge,
            ) as call,
        ):
            with self.assertRaises(RuntimeError):
                env.step(SILENT)
            for _ in range(2):
                obs, info = env.reset()
                self.assertEqual(obs, {"activity": self.events[0], "feedback": None})
                self.assertEqual(info, {})
                obs["activity"]["id"] = "modified"
                self.assertEqual(env.get_obs()["activity"]["id"], self.events[0]["id"])
                with self.assertRaises(AdapterError):
                    env.step({**SILENT, "workflow": {"id": "w"}})
                obs, reward, terminated, truncated, info = env.step(
                    {**OFFER, "workflow": {"id": "w", "goal": "Recording guide"}}
                )
                self.assertEqual((reward, terminated, truncated), (1, False, False))
                self.assertEqual(
                    obs, {"activity": self.events[1], "feedback": "Accept"}
                )
                self.assertNotIn("private judgment", json.dumps(obs))
                info["decision"]["reward"] = -999
                request = call.call_args.args[0]
                self.assertEqual(len(request.activity), 1)
                self.assertEqual(request.credited_cards, [])
                self.assertEqual(request.interaction_history, [])
                obs, reward, terminated, truncated, _ = env.step(OFFER)
                self.assertEqual((reward, terminated, truncated), (-0.5, True, False))
                self.assertEqual(obs, {"activity": None, "feedback": "Reject"})
                self.assertEqual(env.get_obs(), obs)
                with self.assertRaises(RuntimeError):
                    env.step(SILENT)
                rewards, report = env.evaluate_task_performance()
                self.assertEqual(rewards["reward"], 0.5)
                self.assertEqual(len(report["windows"]), 2)
            self.assertEqual(call.call_count, 4)
        env.close()
        with self.assertRaises(RuntimeError):
            env.get_obs()

    def test_rejected_actions_and_judge_errors_do_not_advance(self):
        with UserSenseEnv(self.case, self.events) as env:
            obs, _ = env.reset()
            with self.assertRaises(ValidationError):
                env.step({"support": [{}, {}]})
            with self.assertRaisesRegex(ValueError, "Configure a task judge"):
                env.step({**OFFER, "workflow": {"id": "w", "goal": "draft"}})
            with self.assertRaises(AdapterError):
                env.step({**SILENT, "workflow": {"id": "w"}})
            self.assertEqual(env.get_obs(), obs)
            obs, reward, terminated, truncated, _ = env.step(SILENT)
            self.assertEqual((reward, terminated, truncated), (0, False, False))
            self.assertIsNone(obs["feedback"])
            self.assertEqual(obs["activity"], self.events[1])

    def test_truncation_closes_lazy_stream_without_fetching_next_event(self):
        reads = []

        def source():
            try:
                for e in self.events:
                    reads.append(e["id"])
                    yield e
            finally:
                reads.append("closed")

        with UserSenseEnv(self.case, source, max_steps=1) as env:
            env.reset()
            env.reset()
            obs, reward, terminated, truncated, _ = env.step(SILENT)
            self.assertEqual((reward, terminated, truncated), (0, False, True))
            self.assertEqual(obs, {"activity": None, "feedback": None})
            self.assertEqual(reads, [self.events[0]["id"], "closed"] * 2)
            self.assertEqual(env.evaluate_task_performance()[0], {"completed": 0})
            with self.assertRaises(RuntimeError):
                env.step(SILENT)

    def test_natural_end_wins_at_time_limit(self):
        case, events = prepare(SUBJECT, "day-1", count=1)
        with UserSenseEnv(case, events, max_steps=1) as env:
            env.reset()
            self.assertEqual(env.step(SILENT)[2:4], (True, False))

    def test_malformed_recordings_fail_closed(self):
        for stream in [self.events[::-1], self.events[:1], self.events * 2]:
            with self.subTest(size=len(stream)), UserSenseEnv(self.case, stream) as env:
                with self.assertRaises(ValueError):
                    env.reset()
                    env.step(SILENT)
                    env.step(SILENT)
                with self.assertRaises(RuntimeError):
                    env.get_obs()
