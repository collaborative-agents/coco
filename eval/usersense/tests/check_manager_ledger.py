import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
from manager_ledger import Delta, apply, extract, initialize, validate


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        initialize(self.db)
        self.messages = [dict(channel="team", event="m1")]

    def delta(self, key=0, state="open"):
        return Delta.model_validate(
            dict(
                updates=[
                    dict(
                        id=key,
                        source=1,
                        kind="assignment",
                        state=state,
                        owner="Bob",
                        issue="Check rollout",
                        evidence="owner tagged",
                    )
                ],
                proposal=dict(update=1, priority=3, task="Check status"),
            )
        )

    def test_resolution_and_cross_channel(self):
        with self.db:
            self.assertFalse(apply(self.db, 1, self.delta(), self.messages, 4))
            self.assertTrue(
                apply(
                    self.db,
                    2,
                    self.delta(1, "acknowledged"),
                    [dict(channel="ops", event="m2")],
                    3,
                )
            )
            self.assertFalse(
                apply(self.db, 3, self.delta(1, "resolved"), self.messages, 2)
            )
            self.assertFalse(apply(self.db, 4, self.delta(1, "open"), self.messages, 2))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM items").fetchone()[0], 1)
        self.assertEqual(
            self.db.execute("SELECT source FROM changes ORDER BY seq").fetchall(),
            [("m1",), ("m2",), ("m1",), ("m1",)],
        )

    def test_no_offer_on_resolved_item(self):
        self.assertFalse(
            apply(self.db, 1, self.delta(state="resolved"), self.messages, 2)
        )

    def test_grounding(self):
        payload = dict(current=self.messages, register=[])
        with self.assertRaises(ValueError):
            validate(self.delta(5), payload)
        d = self.delta()
        d.updates[0].source = 2
        with self.assertRaises(ValueError):
            validate(d, payload)
        d = self.delta()
        d.proposal.update = 2
        with self.assertRaises(ValueError):
            validate(d, payload)

    def test_cache_key_depends_on_state(self):
        payload = dict(current=self.messages, register=[])
        with (
            TemporaryDirectory() as tmp,
            patch.dict(
                "os.environ", HOSTED_VLLM_API_BASE="local", HOSTED_VLLM_API_KEY="unused"
            ),
            patch(
                "manager_ledger.complete",
                return_value=(self.delta().model_dump_json(), {}),
            ) as call,
        ):
            extract(payload, "model", Path(tmp))
            extract(payload, "model", Path(tmp))
            self.assertEqual(call.call_count, 1)
            extract(dict(payload, register=[dict(id=1)]), "model", Path(tmp))
            self.assertEqual(call.call_count, 2)

    def test_feedback_does_not_change_tracker_input(self):
        import json
        from types import SimpleNamespace
        from manager_ledger import track

        payloads = []

        def record(payload, model, cache):
            payloads.append(payload)
            return self.delta() if len(payloads) % 2 == 1 else self.delta(1, "resolved")

        with (
            TemporaryDirectory() as tmp,
            patch("manager_ledger.extract", side_effect=record),
        ):
            for seq in [3, 7]:
                db = sqlite3.connect(":memory:")
                self.addCleanup(db.close)
                db.row_factory = sqlite3.Row
                initialize(db)
                db.execute("ATTACH DATABASE ':memory:' AS replay")
                db.execute("CREATE TABLE replay.trigger(seq,kind,payload)")
                item = dict(
                    event_id="msg",
                    payload=dict(channel_id="team", author="Manager A", text="check"),
                )
                data = json.dumps(
                    dict(
                        payload=dict(
                            activity=dict(supported_person="Manager A", events=[item])
                        )
                    )
                )
                db.execute("INSERT INTO replay.trigger VALUES(2,'activity',?)", (data,))
                db.execute(
                    "INSERT INTO replay.trigger VALUES(?,'activity',?)", (seq, data)
                )
                if seq > 3:
                    db.execute(
                        "INSERT INTO replay.trigger VALUES(3,'preference_feedback','{}')"
                    )
                obj = SimpleNamespace(
                    db=db,
                    cache=Path(tmp),
                    model="demo",
                    trace=SimpleNamespace(record=lambda *args: None),
                )
                track(obj, 2)
                track(obj, seq)
        self.assertEqual(payloads[:2], payloads[2:])

    def test_hybrid_routes_open_conflicts_only(self):
        from ledger_hybrid import signals

        data = dict(supported_person="Manager A", events=[])
        update = self.delta()
        update.updates[0].kind = "conflict"
        self.assertTrue(signals(data, data, update, "selective")[1])
        update.updates[0].state = "resolved"
        self.assertFalse(signals(data, data, update, "selective")[1])

    def test_evidence_filter(self):
        from ledger_evidence import urgent

        u = self.delta().updates[0]
        u.kind = "conflict"
        u.evidence = "conflicting instructions"
        self.assertTrue(urgent(u, "", "direct"))
        u.state = "resolved"
        self.assertFalse(urgent(u, "", "direct"))
        u.state = "open"
        u.kind = "question"
        self.assertTrue(urgent(u, "What is the cost?", "direct"))
        self.assertFalse(urgent(u, "Why?", "direct"))
        self.assertTrue(urgent(u, "Why?", "escalation"))

    def test_activity_prefix(self):
        from manager_ledger import activity_hash

        first = activity_hash("", [{"text": "one"}])
        other = activity_hash("", [{"text": "two"}])
        self.assertNotEqual(activity_hash(first, []), activity_hash(other, []))
