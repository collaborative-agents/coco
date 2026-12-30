import json
import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
import reward_fit
from reward_agent import active_channels, history
from replay import save


class RewardLearningTests(unittest.TestCase):
    def test_total_reward_then_acceptances_then_fewer_offers(self):
        def score(r, a, n):
            return dict(reward=r, accepted=a, offers=n)

        variants = {
            "one": dict(a=score(3, 3, 3), b=score(-4, 0, 4)),
            "two": dict(a=score(0, 0, 0), b=score(0, 0, 0)),
            "three": dict(a=score(0, 1, 2), b=score(0, 0, 0)),
        }
        self.assertEqual(reward_fit.select(variants), "three")
        variants["four"] = dict(a=score(0, 1, 3), b=score(0, 0, 0))
        self.assertEqual(reward_fit.select(variants), "three")

    def test_causal_history(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("ATTACH ':memory:' AS replay")
        db.execute("CREATE TABLE replay.trigger(seq,kind,payload)")
        for seq, ch in enumerate(["a", "b", "a", "a", "a"]):
            event = dict(
                payload=dict(channel_id=ch, author="bot", result_text=str(seq)),
                wall_time=seq,
            )
            data = dict(payload=dict(activity=dict(events=[event])))
            db.execute(
                "INSERT INTO replay.trigger VALUES (?,'activity',?)",
                (seq, json.dumps(data)),
            )
        self.assertEqual([x[0] for x in history(db, 3, {"a"})], [0, 2])
        self.assertEqual([x[0] for x in history(db, 3, {"a"}, 1)], [2])

    def test_channels(self):
        def msg(channel, author, mentions):
            return dict(
                payload=dict(channel_id=channel, author=author, mentions=mentions)
            )

        activity = dict(
            supported_person="a",
            events=[msg("c", "b", ["a"]), msg("d", "a", []), msg("e", "b", [])],
        )
        self.assertEqual(active_channels(activity), {"c", "d"})

    def test_revision_gets_validation_errors(self):
        with TemporaryDirectory() as tmp, patch.object(reward_fit, "ask") as ask:
            rejected = dict(
                prediction=dict(support=[dict(tasks=["bad offer"])]),
                outcome="unmatched",
                match=dict(reason="already done"),
                reward=-1,
            )
            save(Path(tmp) / "report.json", dict(windows=[rejected]))
            data = dict(days={"day": dict(cards=[dict(card=1, issue="missing")])})
            ask.return_value = reward_fit.Update(
                generator="a" * 40, intervene="b" * 40, offer="c" * 40
            )
            updated = reward_fit.refine(
                {}, dict(retrieval="recent"), {"x": dict(folder=tmp)}, {"x": (data, [])}
            )
            feedback = ask.call_args.args[2]["feedback"][0]
            self.assertEqual(feedback["missed"], ["missing"])
            self.assertEqual(feedback["offers"][0]["reason"], "already done")
            self.assertEqual(updated["retrieval"], "recent")

    def test_refuse_changed_policy(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            save(root / "frozen.json", {"v/person": "bad hash"})
            (root / "v").mkdir()
            save(root / "v/person.json", {})
            with self.assertRaisesRegex(ValueError, "Frozen policy"):
                reward_fit.run_batch(
                    type("Pool", (), {"map": staticmethod(map)})(),
                    root,
                    {"v": {}},
                    {"person": {}},
                    {},
                    {},
                )
