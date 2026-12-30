"""Unit tests for QA D's role-based retrieval and decision context."""

import json
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))

from qa_d_general import General, conversations, retrieve


def window(*people):
    return dict(
        supported_person="QA D",
        events=[
            dict(
                payload=dict(
                    author=person, author_kind="human", channel_id="A", text="signal"
                )
            )
            for person in people
        ],
    )


class GeneralQATests(unittest.TestCase):
    def test_novel_topic(self):
        self.assertTrue(conversations(window("QA D")))
        self.assertTrue(conversations(window("X", "Y", "Z")))
        case = window("X")
        case["events"][0]["payload"]["mentions"] = ["QA D"]
        self.assertTrue(conversations(case))

    def test_filter(self):
        self.assertFalse(conversations(window("X", "Y")))
        case = window("QA D")
        case["events"][0]["payload"]["author_kind"] = "bot"
        self.assertFalse(conversations(case))
        with self.assertRaises(ValueError):
            conversations(dict(supported_person="other", events=[]))

    def test_retrieval(self):
        rows = [[0, "A", "T", "历史数据"], [1, "B", "T", "历史数据"]]
        rows.extend([i, "A", "T", "update"] for i in range(2, 42))
        result = retrieve({"A": [{"text": "数据丢失"}]}, rows)
        self.assertEqual(result, [rows[0]] + rows[-12:])

    def test_causal_context(self):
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
        for i in (1, 2, 3):
            current = window("QA D")
            event = current["events"][0]
            event["wall_time"] = i
            event["payload"]["text"] = str(i)
            payload = json.dumps(dict(payload=dict(activity=current)))
            reply = json.dumps(dict(support=[dict(tasks=[str(i)])]))
            agent.db.execute(
                "INSERT INTO replay.trigger VALUES (?,?,?,?)", (i, i, "activity", payload)
            )
            agent.db.execute("INSERT INTO replay.prediction VALUES (?,?)", (i, reply))
        context = agent.context(2)
        self.assertEqual(context["earlier_offers"], [["1"]])
        self.assertEqual(context["earlier_evidence"], [[1, "A", "QA D", "1"]])
        self.assertIn("QA D", agent.instruction())
