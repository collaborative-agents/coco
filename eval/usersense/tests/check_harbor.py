"""Exercise a materialized trial over HTTP and compare its grades to local replay."""

import json
import runpy
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import HTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests/fixtures"
QUIET = ROOT / "examples/quiet_agent.py"
build = runpy.run_path(str(ROOT / "harbor/build_task.py"))["build"]


class HarborReplayTest(unittest.TestCase):
    def test_two_day_trial(self):
        with tempfile.TemporaryDirectory() as tmp:
            task = Path(tmp) / "demo"
            build(DATA, "demo", task)
            service = runpy.run_path(str(task / "environment/replay/service.py"))
            verify = runpy.run_path(str(task / "tests/verify.py"))["verify"]
            case = task / "tests/case.json"
            transcript = Path(tmp) / "predictions.jsonl"
            output = Path(tmp) / "results"
            events = task / "environment/replay/events.jsonl"
            with (
                transcript.open("x") as journal,
                HTTPServer(("127.0.0.1", 0), service["Handler"]) as server,
                subprocess.Popen(
                    [sys.executable, QUIET],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                ) as adapter,
            ):
                prepared = json.loads(case.read_text())
                profile = prepared["profile"]
                env = service["UserSenseEnv"](
                    prepared, lambda: service["recorded_activities"](events, profile)
                )
                server.session = service["AgentSession"](env, profile, journal)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()

                def exchange(reply=None):
                    endpoint = "events" if reply is None else "reply"
                    payload = None if reply is None else json.dumps(reply).encode()
                    request = Request(
                        f"http://127.0.0.1:{server.server_port}/{endpoint}",
                        data=payload,
                    )
                    with urlopen(request, timeout=5) as response:
                        return json.load(response)

                try:
                    batch = exchange()
                    seen = []
                    while not batch["done"]:
                        self.assertEqual(exchange(), batch)
                        for event in batch["events"]:
                            seen.append(event.get("kind", event["type"]))
                            print(json.dumps(event), file=adapter.stdin, flush=True)
                        reply = json.loads(adapter.stdout.readline())
                        if reply["type"] == "prediction":
                            with self.assertRaises(HTTPError) as rejected:
                                exchange({**reply, "trigger_id": "some-other-window"})
                            self.assertEqual(rejected.exception.code, 400)
                            self.assertEqual(exchange(), batch)
                        batch = exchange(reply)
                    self.assertEqual(
                        seen,
                        [
                            "start",
                            "activity",
                            "activity",
                            "activity",
                        ],
                    )
                finally:
                    env.close()
                    server.shutdown()
                    thread.join()
                    adapter.stdin.close()
                self.assertEqual(adapter.wait(timeout=5), 0)
            verify(case, transcript, output)
            report = json.loads((output / "report.json").read_text())
            local = subprocess.check_output(
                [
                    sys.executable,
                    "-m",
                    "usersense.cli",
                    "--data",
                    DATA,
                    "--persona",
                    "demo",
                    "--all-days",
                    "--agent",
                    sys.executable,
                    QUIET,
                ]
            )
            self.assertEqual(report, json.loads(local))
            rewards = json.loads((output / "reward.json").read_text())
            self.assertEqual(rewards["workflow_identity"], 1)
            self.assertEqual(rewards["reward"], 0)
            self.assertEqual(rewards["coverage"], 0)
            self.assertEqual(rewards["completed"], 1)
            rows = transcript.read_text().splitlines()
            for invalid in (rows[:-1], rows[::-1], ["{"]):
                transcript.write_text("\n".join(invalid))
                verify(case, transcript, output)
                self.assertEqual(
                    json.loads((output / "reward.json").read_text()), {"completed": 0}
                )

    def test_chronological_slice(self):
        with tempfile.TemporaryDirectory() as tmp:
            task = Path(tmp) / "slice"
            build(DATA, "demo", task, "day-1", start_window=2, count=1)
            events = list(
                map(
                    json.loads,
                    (task / "environment/replay/events.jsonl").read_text().splitlines(),
                )
            )
            self.assertEqual([e["id"] for e in events], ["start-1", "demo/day-1/call"])
            self.assertEqual(events[0]["version"], 2)
            self.assertNotIn("candidate", json.dumps(events))
            case = json.loads((task / "tests/case.json").read_text())
            self.assertEqual(case["days"]["day-1"]["cards"], [])
            with self.assertRaisesRegex(ValueError, "new task directory"):
                build(DATA, "demo", task)

    def test_reuse_validates_recording(self):
        with tempfile.TemporaryDirectory() as tmp:
            task = Path(tmp) / "source"
            build(
                ROOT / "examples/data",
                "01-kyel-snippet",
                task,
                "day-1",
                window_images=True,
            )
            events = task / "environment/replay/events.jsonl"
            self.assertIn("jpeg_base64", events.read_text())
            build(
                ROOT / "examples/data",
                "01-kyel-snippet",
                Path(tmp) / "copy",
                "day-1",
                window_images=True,
                reuse_task=task,
            )
            events.write_text(events.read_text() + "\n")
            with self.assertRaisesRegex(ValueError, "digest"):
                build(
                    ROOT / "examples/data",
                    "01-kyel-snippet",
                    Path(tmp) / "bad",
                    "day-1",
                    window_images=True,
                    reuse_task=task,
                )
