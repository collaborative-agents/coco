"""Follow-up routing and causal evidence tests without model access."""

import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
from followup_agent import Followup, routes


def msg(text, author="A", channel="public", kind="human", day=1):
    return dict(
        wall_time=f"2026-05-{day:02}T09:00:00+08:00",
        payload=dict(text=text, author=author, channel_id=channel, author_kind=kind),
    )


def activity(me, *events):
    return dict(supported_person=me, events=list(events))


class FollowupTests(unittest.TestCase):
    def test_quantitative_request(self):
        event = msg(
            "Supplier balance will run out in six hours. How much should we top up?"
        )
        for role in ("QA D", "Ops B"):
            choice = list(routes(activity(role, event), {}))
            self.assertEqual(choice[0][1], "runway")
            self.assertIn("burn", choice[0][3])
        self.assertFalse(list(routes(activity("QA C", event), {})))

    def test_dont_join_channels(self):
        data = activity(
            "Ops B",
            msg("balance will run out in six hours"),
            msg("top up", channel="other"),
        )
        self.assertFalse(list(routes(data, {})))

    def test_no_bot_or_routine_trigger(self):
        for event in (
            msg("balance will run out in six hours. top up", kind="bot"),
            msg("balance low"),
        ):
            self.assertFalse(list(routes(activity("Ops B", event), {})))

    def test_ownership(self):
        choice = list(
            routes(
                activity(
                    "QA D", msg("quota is low"), msg("I am not authorized to recharge")
                ),
                {},
            )
        )
        self.assertEqual(choice[0][1], "ownership")

    def test_unconfirmed_migration(self):
        choice = list(
            routes(
                activity(
                    "QA C", msg("测试环境失败，迁移脚本记得补下", "QA C"), msg("ok")
                ),
                {},
            )
        )
        self.assertEqual(choice[0][1], "schema change")

    def test_short_reply_needs_prior_evidence(self):
        data = activity("QA D", msg("can disable"))
        for history in ({}, {"mail": [["now", "elsewhere", "A", "verification code"]]}):
            self.assertFalse(list(routes(data, history)))

    def test_history_and_dedup(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            db = sqlite3.connect(path / "replay.sqlite")
            db.execute(
                "CREATE TABLE trigger(seq INTEGER,id TEXT,kind TEXT,payload TEXT)"
            )
            for i, event in enumerate(
                [
                    msg("shared mailbox verification code"),
                    msg("can disable", day=2),
                    msg("can disable", day=3),
                    msg("can disable", day=9),
                    msg("future mailbox change", day=10),
                ],
                1,
            ):
                obj = dict(payload=dict(activity=activity("QA D", event)))
                db.execute(
                    "INSERT INTO trigger VALUES(?,?,'activity',?)",
                    (i, str(i), json.dumps(obj)),
                )
            db.commit()
            db.close()
            agent = Followup(path, "mock", total_queries=10)
            agent.person = "QA D"
            try:
                self.assertIsNone(agent.context(1))
                current = agent.context(2)
                self.assertIn("shared mailbox", str(current["related_records"]))
                self.assertNotIn("future", str(current))
                self.assertIsNotNone(agent.context(3))
                agent.db.execute(
                    "INSERT INTO observation VALUES('2','offered',?)",
                    (json.dumps({"support": [{"tasks": ["Clarify filtering"]}]}),),
                )
                self.assertIsNone(agent.context(3))
                self.assertIsNotNone(agent.context(4))
            finally:
                agent.reader.close()
                agent.db.close()
                agent.trace.db.close()
