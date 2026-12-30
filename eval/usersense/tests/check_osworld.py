"""OSWorld-Persona split isolation, session order, grading and media."""

import base64
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image
from usersense.data.episode import prepare
from usersense.data.trajectory import with_media
from usersense.env import UserSenseEnv
from usersense.protocol import start_event

DATASET = "osworld-persona"


def example(session, start, label):
    return {
        "session": session,
        "timestamps": [f"00:{start:02}", f"00:{start + 2:02}"],
        "images": ["images/a.png", "images/b.png"],
        "summarized_observation": f"Observation at {start}",
        "want_support": label,
        "user_intent": ["private A", "private B"],
        "required_context_for_support": ["private context"],
        "rationale": "private explanation",
    }


class OSWorld(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.person = Path(directory.name) / "reserved_drafts"
        self.write("train", [example("old", 1, "yes")])
        self.write(
            "test",
            [
                example("087", 10, "yes"),
                example("005", 0, "no"),
                example("087", 3, "no"),
            ],
        )

    def write(self, split, rows):
        path = self.person / split / "annotations.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows))

    def test_history_and_order(self):
        case, events = prepare(self.person, dataset=DATASET)
        self.assertEqual([e["at_ms"] for e in events], [5000, 12000, 2000])
        self.assertEqual(events[2]["day_start_offset_ms"], 86_400_000)
        self.assertEqual(events[0]["payload"]["start_ns"], 3_000_000_000)
        self.assertEqual(len(case["days"]["day-1"]["cards"][0]["candidates"]), 2)
        self.assertEqual(case["days"]["day-2"]["cards"], [])
        history = events[0]["payload"]["activity"].pop("history")
        self.assertEqual(
            [(r["session"], r["want_support"]) for r in history], [("old", "yes")]
        )
        self.assertNotIn("history", json.dumps(case))
        self.assertNotIn("private", json.dumps(history))
        for token in (
            "reserved_drafts",
            "private",
            "want_support",
            "history",
            "images",
        ):
            self.assertNotIn(token, json.dumps(events))
        sliced, events = prepare(
            self.person, day="day-1", dataset=DATASET, start_window=2, count=1
        )
        self.assertEqual(events[0]["payload"]["activity"]["history"], history)
        self.assertEqual(sliced["days"]["day-1"]["cards"][0]["anchors"], ["2"])

    def test_images(self):
        root = self.person / "test/images"
        root.mkdir()
        for name in ("a", "b"):
            Image.new("RGB", (10, 10)).save(root / f"{name}.png")
        for profile, expected in [
            ("foreground+screen", [10000, 12000]),
            ("foreground+latest", [12000]),
        ]:
            case, events = prepare(
                self.person,
                day="day-1",
                dataset=DATASET,
                profile=profile,
                start_window=2,
                count=1,
            )
            self.assertEqual(
                start_event(case["profile"])["modalities"], [DATASET, "screen"]
            )
            event = next(with_media(self.person, events, case["profile"]))
            activity = event["payload"]["activity"]
            frames = activity.get("screens") or [activity["screen"]]
            self.assertEqual(
                [f["session_time_ns"] // 1_000_000 for f in frames], expected
            )
            self.assertTrue(
                all(
                    base64.b64decode(f["jpeg_base64"]).startswith(b"\xff\xd8")
                    for f in frames
                )
            )

    def test_decision_metrics(self):
        case, events = prepare(self.person, dataset=DATASET)
        with UserSenseEnv(case, events) as env:
            env.reset()
            for i in range(3):
                offer = [{"tasks": ["Offer help"], "urgency": "now"}] if i == 0 else []
                env.step({"support": offer, "workflow": None})
            rewards, report = env.evaluate_task_performance()
            self.assertEqual(rewards["reward"], -1)
            metrics = report["support_decisions"]
            self.assertEqual(metrics["false_positive"], 1)
            self.assertEqual(metrics["false_negative"], 1)
            self.assertEqual(metrics["accuracy"], 1 / 3)

    def test_invalid_label(self):
        self.write("test", [example("one", 0, "unknown")])
        with self.assertRaisesRegex(ValueError, "want_support"):
            prepare(self.person, dataset=DATASET)
