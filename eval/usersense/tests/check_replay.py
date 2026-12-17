"""Exercise causal event boundaries, private labels and the adapter protocol."""

import asyncio
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from usersense.cli.jsonl import run_agent
from usersense.data.opportunities import load_windows
from usersense.data.trajectory import prepare, support_window_points
from usersense.env import UserSenseEnv
from usersense.models.events import Activity
from usersense.models.replies import AdapterError
from usersense.protocol import AgentSession

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
DATA = Path(__file__).parent / "fixtures"
RAW = DATA / "demo/simulation/day-1/session/raw"


class ReplayTest(unittest.TestCase):
    def test_each_window_gets_a_public_trigger_without_labels(self):
        rows = [
            ("later", 2_000_000_000, 2_000_000_001, "yes"),
            ("empty", 2_000_000_000, 2_000_000_000, "yes"),
            ("quiet", 1_999_999_999, 2_000_000_000, "no"),
            ("unknown", 0, 1, None),
        ]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "windows.jsonl"
            path.write_text(
                "".join(
                    json.dumps(
                        {
                            "window_id": ident,
                            "start_ns": start,
                            "end_ns": end,
                            "final_need_support": label,
                            "candidate_tasks": ["private task"],
                        }
                    )
                    + "\n"
                    for ident, start, end, label in rows
                )
            )
            events = list(
                support_window_points(RAW, load_windows(path).values(), "demo", "day-1")
            )
        self.assertEqual(
            [event["id"].split("/")[-1] for event in events],
            ["unknown", "empty", "quiet", "later"],
        )
        self.assertEqual([event["at_ms"] for event in events], [1, 2000, 2000, 2001])
        self.assertEqual(
            [event["payload"]["activity"]["app"] for event in events],
            [None, "Editor", "Editor", "Calls"],
        )
        for event in events:
            Activity.model_validate(event)
            self.assertNotIn("final_need_support", json.dumps(event))
            self.assertNotIn("private task", json.dumps(event))

    def test_full_day(self):
        output = subprocess.check_output(
            [
                sys.executable,
                "-m",
                "usersense.cli",
                "--data",
                str(DATA),
                "--persona",
                "demo",
                "--all-windows",
                "--agent",
                sys.executable,
                str(EXAMPLES / "quiet_agent.py"),
            ]
        )
        report = json.loads(output)
        self.assertEqual(
            [row["trigger_id"] for row in report["windows"]],
            ["demo/day-1/guide", "demo/day-1/call"],
        )
        self.assertNotIn("recall", report)

    def test_workflow_goal_required_only_when_introducing_id(self):
        case, points = prepare(DATA / "demo", "day-1")
        adapter = """
import json, sys
for line in sys.stdin:
    event = json.loads(line)
    if event["type"] == "start":
        reply = {"type": "ready", "in_reply_to": event["id"]}
    elif event["kind"] == "activity":
        workflow = {"id": "w"}
        if event["id"].endswith("/guide"):
            workflow["goal"] = "Prepare recording"
        reply = {"type": "prediction", "trigger_id": event["id"], "workflow": workflow, "support": []}
    else:
        raise AssertionError(f"Unexpected trigger: {event}")
    print(json.dumps(reply), flush=True)
"""

        def run(case, events):
            with UserSenseEnv(case, events) as env:
                session = AgentSession(env, case["profile"])
                asyncio.run(run_agent(session, [sys.executable, "-c", adapter], 10))
                return env.evaluate_task_performance()[1]["windows"]

        predictions = run(case, points)
        self.assertEqual(predictions[-1]["prediction"]["workflow"], {"id": "w"})
        with self.assertRaisesRegex(AdapterError, "new workflow ID requires a goal"):
            run(*prepare(DATA / "demo", "day-1", start_window=2))

    def test_quiet_agent(self):
        for point in (1, 2):
            output = subprocess.check_output(
                [
                    sys.executable,
                    "-m",
                    "usersense.cli",
                    "--data",
                    str(DATA),
                    "--persona",
                    "demo",
                    "--point",
                    str(point),
                    "--agent",
                    sys.executable,
                    str(EXAMPLES / "quiet_agent.py"),
                ]
            )
            result = json.loads(output)
            self.assertEqual(
                result["proactive_support"]["counts"],
                {"silent": 1},
            )

    def test_final_question_uses_same_worker_without_extra_decision(self):
        case, activities = prepare(DATA / "demo", "day-1")
        last = activities[-1]
        question = {
            "type": "trigger",
            "kind": "question",
            "source": "evaluator",
            "id": "recall",
            "day": last["day"],
            "day_start_offset_ms": 0,
            "at_ms": last["at_ms"],
            "payload": {"prompt": "Which app was last visible?", "fields": ["app"]},
        }
        with UserSenseEnv(case, activities) as env:
            session = AgentSession(env, case["profile"])
            answer = asyncio.run(
                run_agent(
                    session,
                    [sys.executable, str(EXAMPLES / "quiet_agent.py")],
                    10,
                    question=question,
                )
            )
            self.assertEqual(
                answer["fields"]["app"], last["payload"]["activity"]["app"]
            )
            self.assertEqual(
                len(env.evaluate_task_performance()[1]["windows"]), len(activities)
            )

    def test_adapter_failures_are_incomplete(self):
        case, activities = prepare(DATA / "demo", "day-1", count=1)
        for script, timeout, code in [
            ('print("not json")', 10, "invalid_output"),
            ('print(\'{"type":"ready","in_reply_to":"other"}\')', 10, "invalid_output"),
            ("import time; time.sleep(60)", 0.05, "timeout"),
            ("pass", 10, "worker_exit"),
        ]:
            with self.subTest(code=code), self.assertRaises(AdapterError) as raised:
                with UserSenseEnv(case, activities) as env:
                    session = AgentSession(env, case["profile"])
                    asyncio.run(
                        run_agent(session, [sys.executable, "-c", script], timeout)
                    )
            self.assertEqual(raised.exception.code, code)


if __name__ == "__main__":
    unittest.main()
