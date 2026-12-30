"""Offline tests for semantic QA C triage."""

import json
import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
from qa_c_general import Finding, General, ME, involved


def message(author, text, channel="dev", kind="human", mentions=()):
    return dict(
        wall_time="today",
        payload=dict(
            author=author,
            author_kind=kind,
            text=text,
            channel_id=channel,
            mentions=list(mentions),
        ),
    )


class SemanticQATests(unittest.TestCase):
    def test_involvement(self):
        events = [
            message("A", "Please confirm", mentions=[ME]),
            message("A", "@QA C", "ops"),
            message("bot", "@QA C", "bot", kind="bot"),
            message("QA D", "urgent!", "other"),
        ]
        self.assertEqual(
            involved(dict(supported_person=ME, events=events)), ["dev", "ops"]
        )
        self.assertRaises(
            ValueError, involved, dict(supported_person="QA D", events=[])
        )

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        directory = Path(tmp.name)
        with sqlite3.connect(directory / "replay.sqlite") as db:
            db.execute(
                "CREATE TABLE trigger (seq INTEGER, id TEXT, kind TEXT, payload TEXT)"
            )
            db.execute("CREATE TABLE prediction (reply TEXT)")
            for seq, messages in enumerate(
                [
                    [message("A", "Earlier")],
                    [
                        message("B", "irrelevant", "elsewhere"),
                        message(ME, "The badge is purple"),
                        message("bot", "Details", kind="bot"),
                    ],
                    [message("A", "Future")],
                ],
                1,
            ):
                data = dict(
                    payload=dict(activity=dict(supported_person=ME, events=messages))
                )
                db.execute(
                    "INSERT INTO trigger VALUES (?, ?, 'activity', ?)",
                    (seq, str(seq), json.dumps(data)),
                )
        db.close()
        self.agent = General(directory, "mock", total_queries=6)
        for db in (self.agent.db, self.agent.reader, self.agent.trace.db):
            self.addCleanup(db.close)

    @patch("qa_c_general.ask")
    def test_semantic_route_without_keyword(self, ask):
        ask.return_value = Finding(
            source=1,
            priority="strong",
            change="Color",
            gap="Untracked",
            deliverable="Issue",
        )
        ctx = self.agent.context(2)
        payload = ask.call_args.args[3]
        self.assertEqual(
            [m["text"] for m in payload["current"]], ["The badge is purple", "Details"]
        )
        self.assertEqual([m[-1] for m in payload["prior_chat"]], ["Earlier"])
        self.assertEqual(ctx["possible_actions"][0][0], "dev")
        self.assertEqual(ctx["source_message"]["author"], ME)
        self.assertEqual(ctx["drafting_hints"], [])

    @patch("qa_c_general.ask")
    def test_silence(self, ask):
        self.assertIsNone(self.agent.context(1))
        ask.assert_not_called()
        ask.return_value = Finding(
            source=1, priority="skip", change="Color", gap="none", deliverable="none"
        )
        self.assertIsNone(self.agent.context(2))
        ask.assert_called_once()
