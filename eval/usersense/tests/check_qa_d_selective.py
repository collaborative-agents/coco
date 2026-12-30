"""Selective QA routing tests."""

import json
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))

from qa_d_selective import General, REVIEW, signals


def event(author, text):
    return dict(payload=dict(author=author, author_kind="human", channel_id="A", text=text))


def window(*events):
    return dict(supported_person="QA D", events=list(events))


class SelectiveTests(unittest.TestCase):
    def test_personal(self):
        self.assertEqual(
            signals(window(event("QA D", "new issue")), []), [["A", "semantic review"]]
        )
        self.assertEqual(
            signals(window(event("X", "@QA D investigate")), []), [["A", "semantic review"]]
        )

    def test_peer(self):
        people = [event(n, "status") for n in ("X", "Y", "Z")]
        self.assertFalse(signals(window(*people), []))
        self.assertEqual(
            signals(window(*people, event("QA C", "recovery " * 40)), []),
            [["A", "peer recovery review"]],
        )

    def test_playbook(self):
        current = window(event("QA D", "production build not deployed"))
        plays = signals(current, [])
        self.assertIn("deploy", plays[0][1])

    def test_instruction_switch(self):
        agent = General.__new__(General)
        agent.history = []
        agent.total_queries = 2
        agent.db = sqlite3.connect(":memory:")
        self.addCleanup(agent.db.close)
        agent.db.executescript("""
            ATTACH DATABASE ':memory:' AS replay;
            CREATE TABLE replay.trigger(id, seq, kind, payload);
            CREATE TABLE replay.prediction(trigger_id, reply);
        """)
        agent.db.row_factory = sqlite3.Row
        for i, text in enumerate(["novel issue", "production build not deployed"]):
            current = window(event("QA D", text))
            current["events"][0]["wall_time"] = i
            payload = json.dumps(dict(payload=dict(activity=current)))
            agent.db.execute(
                "INSERT INTO replay.trigger VALUES (?,?,?,?)", (i, i, "activity", payload)
            )
            self.assertTrue(agent.context(i))
            self.assertEqual(REVIEW in agent.instruction(), i == 0)
