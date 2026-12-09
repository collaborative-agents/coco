"""Exercise a local within-day split through the UserSense CLI."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

QUIET = Path(__file__).resolve().parents[1] / "examples/quiet_agent.py"


class WindowReplayTest(unittest.TestCase):
    def test_partial_persona_keeps_day_one_feedback_and_scores_selected_time(self):
        command = [
            sys.executable,
            "-m",
            "usersense.cli",
            "--data",
            QUIET.parent / "data",
            "--all-personas",
            "--replay-fraction",
            "0.2",
            "--support-positive-fraction",
            "1",
        ]
        events = list(
            map(
                json.loads,
                subprocess.check_output([*command, "--preview"]).splitlines(),
            )
        )
        training, feedback, test = events
        self.assertTrue(training["id"].endswith("day-1/w_0023"))
        self.assertEqual(
            [e["id"] for e in feedback["payload"]["examples"]], [training["id"]]
        )
        self.assertTrue(test["id"].endswith("day-2/w_0049"))
        self.assertNotIn("worth_raising", json.dumps(test))

        report = json.loads(
            subprocess.check_output([*command, "--agent", sys.executable, QUIET])
        )
        (persona,) = report["personas"]
        self.assertEqual(len(persona["windows"]), 2)
        self.assertEqual(persona["sampling"]["by_day"]["day-2"]["positive_windows"], 1)
        self.assertEqual(report["proactive_support"]["fn"], 1)
        span = test["payload"]["end_ns"] - test["payload"]["start_ns"]
        self.assertEqual(
            persona["workflow_identity_by_day"]["day-2"]["published_active_ns"], span
        )

    def test_clip_to_selected_period_and_prefer_reviewed_coverage(self):
        with tempfile.TemporaryDirectory() as folder:
            subject = Path(folder) / "demo"
            raw = subject / "simulation/day-2/session/raw"
            raw.mkdir(parents=True)
            (raw / "foreground_timeline.jsonl").write_text(
                '{"monotonic_elapsed_seconds":0,"status":"observed","focused":{"app":"Editor"}}\n'
            )
            # A split on day two trains on the selected prefix, even when day one exists.
            (subject / "simulation/day-1").mkdir()
            labels = subject / "label/day-2/labels/need_support_steps.jsonl"
            labels.parent.mkdir(parents=True)
            rows = [
                {
                    "window_id": f"w{t}",
                    "start_ns": t,
                    "end_ns": t + 10,
                    "workflow_id": wf,
                    "idle": idle,
                    "final_need_support": "no",
                }
                for t, wf, idle in [
                    (0, "other", False),
                    (10, "one", False),
                    (20, "two", False),
                    (30, "one", True),
                    (40, "other", False),
                ]
            ]
            labels.write_text("".join(json.dumps(row) + "\n" for row in rows))
            command = [
                sys.executable,
                "-m",
                "usersense.cli",
                "--data",
                folder,
                "--persona",
                "demo",
                "--day",
                "day-2",
                "--start-window",
                "2",
                "--train-windows",
                "1",
                "--test-windows",
                "2",
            ]
            run = [*command, "--agent", sys.executable, QUIET]
            events = list(
                map(
                    json.loads,
                    subprocess.check_output([*command, "--preview"]).splitlines(),
                )
            )
            self.assertEqual(
                [e["kind"] for e in events],
                ["activity", "preference_feedback", "activity", "activity"],
            )
            self.assertEqual(
                [ex["id"] for ex in events[1]["payload"]["examples"]], [events[0]["id"]]
            )
            path = subject / "label/reviewed_workflows.jsonl"
            path.write_text(
                '{"day":"day-2","start_ns":40,"end_ns":50,"workflow_id":"r"}\n'
            )
            report = json.loads(subprocess.check_output(run))
            self.assertEqual(
                report["split"],
                {
                    "start_window": 2,
                    "train_windows": 1,
                    "test_windows": 2,
                    "cutoff_ns": 20,
                },
            )
            self.assertEqual(
                [w["support_split"] for w in report["windows"]],
                ["training", "evaluation", "evaluation"],
            )
            published = report["workflow_identity"]
            self.assertEqual(published["reference_source"], "published_day")
            self.assertEqual(published["published_active_ns"], 20)
            self.assertEqual(published["reward"], 0.5)
            path.write_text(
                '{"day":"day-2","start_ns":0,"end_ns":25,"workflow_id":"r"}\n'
            )
            reviewed = json.loads(subprocess.check_output(run))["workflow_identity"]
            self.assertEqual(reviewed["reference_source"], "reviewed_workflows")
            self.assertEqual(reviewed["reviewed_active_ns"], 15)
            self.assertEqual(reviewed["reward"], 1.0)


if __name__ == "__main__":
    unittest.main()
