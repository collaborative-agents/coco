"""Exercise a local excerpt through the UserSense CLI."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

QUIET = Path(__file__).resolve().parents[1] / "examples/quiet_agent.py"


class WindowReplayTest(unittest.TestCase):
    def test_partial_persona_scores_selected_time(self):
        command = [
            sys.executable,
            "-m",
            "usersense.cli",
            "--data",
            QUIET.parent / "data",
            "--all-personas",
            "--replay-fraction",
            "0.2",
        ]
        events = list(
            map(
                json.loads,
                subprocess.check_output([*command, "--preview"]).splitlines(),
            )
        )
        first, second = events
        self.assertTrue(first["id"].endswith("day-1/w_0023"))
        self.assertTrue(second["id"].endswith("day-2/w_0048"))
        self.assertNotIn("worth_raising", json.dumps(events))

        report = json.loads(
            subprocess.check_output([*command, "--agent", sys.executable, QUIET])
        )
        (persona,) = report["personas"]
        self.assertEqual(len(persona["windows"]), 2)
        self.assertEqual(report["proactive_support"]["macro_reward_per_hour"], 0)
        self.assertEqual(persona["proactive_support"]["opportunities"], 1)
        span = second["payload"]["end_ns"] - second["payload"]["start_ns"]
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
            # Day two must not inject a warmup recording.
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
                "--count",
                "3",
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
                ["activity"] * 3,
            )
            path = subject / "label/reviewed_workflows.jsonl"
            path.write_text(
                '{"day":"day-2","start_ns":40,"end_ns":50,"workflow_id":"r"}\n'
            )
            report = json.loads(subprocess.check_output(run))
            self.assertEqual(report["proactive_support"]["counts"], {"silent": 3})
            self.assertIsNone(report["proactive_support"]["coverage"])
            published = report["workflow_identity_by_day"]["day-2"]
            self.assertEqual(published["reference_source"], "published_day")
            self.assertEqual(published["published_active_ns"], 20)
            self.assertEqual(published["reward"], 0.5)
            path.write_text(
                '{"day":"day-2","start_ns":0,"end_ns":25,"workflow_id":"r"}\n'
            )
            reviewed = json.loads(subprocess.check_output(run))[
                "workflow_identity_by_day"
            ]["day-2"]
            self.assertEqual(reviewed["reference_source"], "reviewed_workflows")
            self.assertEqual(reviewed["reviewed_active_ns"], 15)
            self.assertEqual(reviewed["reward"], 1.0)


if __name__ == "__main__":
    unittest.main()
