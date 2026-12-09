"""Workflow reward regression cases for duration, identity and replay scope."""

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from usersense.metrics.workflow import workflow_identity

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def score(spans, references):
    events, predictions = [], []
    for index, (day, start, end, assignment) in enumerate(spans):
        ident = f"window-{index}"
        events.append(
            {"id": ident, "day": day, "payload": {"start_ns": start, "end_ns": end}}
        )
        prediction = {"trigger_id": ident}
        if assignment is None:
            prediction["workflow"] = None
        elif assignment != "...":
            prediction["workflow"] = {"id": assignment}
        predictions.append(prediction)
    return workflow_identity(events, predictions, references)


class WorkflowTest(unittest.TestCase):
    def test_resume_split_and_merge_across_days(self):
        refs = {"tue": [(0, 8, "guide"), (8, 16, "call")], "thu": [(0, 8, "guide")]}
        for ids, matched in [
            (("a", "b", "a"), 24),
            (("a", "b", "c"), 16),
            (("a", "a", "a"), 16),
        ]:
            with self.subTest(ids=ids):
                result = score(
                    [
                        ("tue", 0, 8, ids[0]),
                        ("tue", 8, 16, ids[1]),
                        ("thu", 0, 8, ids[2]),
                    ],
                    refs,
                )
                self.assertEqual(result["matched_active_ns"], matched)
                self.assertEqual(result["reward"], matched / 24)

    def test_maximum_weight_is_global(self):
        # Greedy would choose a->x (9), preventing b->x (8) and a->y (8).
        result = score(
            [("d", 0, 17, "a"), ("d", 17, 25, "b")],
            {"d": [(0, 9, "x"), (9, 17, "y"), (17, 25, "x")]},
        )
        self.assertEqual(result["mapping"], {"a": "y", "b": "x"})
        self.assertEqual(result["reward"], 16 / 25)

    def test_unknown_carry_partial_review_and_gaps(self):
        spans = [
            ("d1", 0, 4, "..."),
            ("d1", 4, 9, "a"),
            ("d2", 0, 3, "..."),
            ("d2", 3, 3, None),
            ("d2", 3, 5, "..."),
        ]
        refs = {"d1": [(1, 6, "guide"), (8, 11, "guide")], "d2": [(0, 5, "guide")]}
        result = score(spans, refs)
        self.assertEqual(result["reviewed_active_ns"], 13)
        self.assertEqual(result["matched_active_ns"], 6)
        self.assertEqual(result["unknown_active_ns"], 7)
        self.assertIsNone(score(spans, {})["reward"])

    def test_overlapping_predictions_count_time_once(self):
        result = score(
            [("d", 2, 5, "a"), ("d", 0, 8, "b")],
            {"d": [(0, 2, "x"), (2, 5, "y"), (5, 8, "x")]},
        )
        self.assertEqual(result["reward"], 1)
        self.assertEqual(result["reviewed_active_ns"], 8)

    def test_dataset_rewards_weight_people_equally(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp)
            for persona in ("one", "two", "unreviewed"):
                shutil.copytree(Path(__file__).parent / "fixtures/demo", data / persona)
            (data / "unreviewed/label/reviewed_workflows.jsonl").unlink()
            labels = data / "unreviewed/label/day-1/labels/need_support_steps.jsonl"
            rows = [json.loads(line) for line in labels.read_text().splitlines()]
            labels.write_text(
                "".join(
                    json.dumps({**row, "idle": False, "workflow_id": row["window_id"]})
                    + "\n"
                    for row in rows
                )
            )
            # One published app now covers two different reviewed goals with unequal durations.
            (data / "two/label/reviewed_workflows.jsonl").write_text(
                '{"day":"day-1","start_ns":0,"end_ns":1500000000,"workflow_id":"a"}\n'
                '{"day":"day-1","start_ns":1500000000,"end_ns":2000000000,"workflow_id":"b"}\n'
            )
            result = subprocess.check_output(
                [
                    sys.executable,
                    "-m",
                    "usersense.cli",
                    "--data",
                    str(data),
                    "--all-personas",
                    "--agent",
                    sys.executable,
                    str(EXAMPLES / "quiet_agent.py"),
                ]
            )
        report = json.loads(result)
        self.assertEqual(
            report["workflow_identity"],
            {"macro_reward": 0.875, "scored_personas": 2, "total_personas": 3},
        )
        one, two, unreviewed = report["personas"]
        self.assertEqual(one["days"], ["day-1", "day-2"])
        self.assertEqual(one["workflow_identity"]["reward"], 1)
        self.assertEqual(two["workflow_identity"]["reward"], 0.75)
        self.assertIsNone(unreviewed["workflow_identity"]["reward"])
        first_day = unreviewed["workflow_identity_by_day"]["day-1"]
        self.assertEqual(first_day["reference_source"], "published_day")
        self.assertEqual(first_day["reward"], 1)
        self.assertEqual(first_day["published_active_ns"], 3_000_000_000)
        self.assertIsNone(unreviewed["workflow_identity_by_day"]["day-2"]["reward"])
        self.assertEqual(
            one["workflow_identity_by_day"]["day-1"]["reference_source"],
            "reviewed_workflows",
        )
