import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
import optimize
from policy import Rule, matches
from replay import read, split_all, subset


def episode(name):
    days = {"1": {"cards": []}}
    events = []
    for i in (1, 2):
        days["1"]["cards"].append(
            dict(
                card=i,
                anchors=[str(i)],
                shared_opportunity_id=str(i),
                rubric={"constraints": []},
            )
        )
        activity = dict(events=[dict(event_id=str(i))])
        if i == 1:
            activity["snapshot"] = {"team": "test"}
        events.append(
            dict(
                day="1",
                id=f"{name}/{i}",
                payload=dict(start_ns=i * 2, end_ns=i * 2 + 1, activity=activity),
            )
        )
    return dict(days=days, windows=[{"observation": {}} for _ in events]), events


class TransferTests(unittest.TestCase):
    def test_gate(self):
        activity = dict(
            supported_person="me",
            events=[
                {"payload": dict(channel_id="a", author="me", text="Bug")},
                {"payload": dict(channel_id="b", author="other", text="日志")},
            ],
        )
        rule = Rule(
            actor="author",
            cues=[["bug"], ["logs", "日志"]],
            play="Request missing diagnostic logs",
        )
        self.assertFalse(matches(activity, [rule]))
        activity["events"][1]["payload"]["channel_id"] = "a"
        self.assertEqual(matches(activity, [rule]), [(0, "a")])
        rule.actor = "recipient"
        self.assertFalse(matches(activity, [rule]))
        activity["events"][1]["payload"]["mentions"] = ["me"]
        self.assertEqual(matches(activity, [rule]), [(0, "a")])

    def test_split(self):
        case, events = episode("a")
        part, stream = subset(case, events, [1])
        self.assertEqual(part["days"]["1"]["cards"][0]["card"], 1)
        self.assertEqual(stream[0]["payload"]["activity"]["snapshot"], {"team": "test"})
        self.assertNotIn("snapshot", events[1]["payload"]["activity"])
        case["days"]["1"]["cards"][0]["anchors"].append("2")
        with self.assertRaisesRegex(ValueError, "straddles"):
            subset(case, events, [1])

    def test_global_overlap(self):
        with TemporaryDirectory() as tmp, patch("replay.prepare") as prepare:
            for n in ["a", "b"]:
                folder = Path(tmp) / n
                folder.mkdir()
                (folder / "index.json").touch()
            a, b = episode("a"), episode("b")
            prepare.side_effect = [a, b]
            _, split = split_all(Path(tmp), 3, {})
            self.assertEqual(split["distinct"][0], dict(events=1, opportunities=1))
            b[0]["days"]["1"]["cards"][1]["shared_opportunity_id"] = "1"
            prepare.side_effect = [a, b]
            with self.assertRaisesRegex(ValueError, "overlap in opportunities"):
                split_all(Path(tmp), 3, {})

    def test_leave_one_out(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = {k: dict(rules=[k]) for k in "abc"}
            manifest = optimize.freeze(root, selected)
            self.assertEqual(read(root / "others-b.json"), ["a", "c"])
            self.assertEqual(
                manifest["policies"]["others-b.json"]["sources"], ["a", "c"]
            )
            self.assertEqual(read(root / "pooled-b.json"), ["b", "a", "c"])
            self.assertEqual(read(root / "personal-b.json"), ["b"])

    def test_train_selection(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(optimize, "examples", return_value=[]),
            patch.object(optimize, "feedback", return_value=[]),
            patch.object(optimize, "trial") as trial,
        ):
            trial.side_effect = [
                dict(reward=1, offers=3),
                dict(reward=1, offers=1),
                dict(reward=0, offers=0),
            ]
            result = optimize.fit(
                {}, Path(tmp), "person", ({"supported_person": "person"}, []), 3
            )
            self.assertEqual(result["round"], 1)
