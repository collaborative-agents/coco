"""Exercise a materialized trial over HTTP and compare its grades to local replay."""

import hashlib
import json
import runpy
import subprocess
import sys
import tempfile
import threading
import tomllib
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
                events.open() as stream,
                transcript.open("x") as journal,
                HTTPServer(("127.0.0.1", 0), service["Handler"]) as server,
                subprocess.Popen(
                    [sys.executable, QUIET],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                ) as adapter,
            ):
                server.session = service["Session"](map(json.loads, stream), journal)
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
                            "preference_feedback",
                            "activity",
                            "preference_feedback",
                            "activity",
                        ],
                    )
                finally:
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
            self.assertEqual(rewards["offer_f1"], 0)
            self.assertEqual(rewards["episode_f1"], 0)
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
            build(DATA, "demo", task, "day-1", (1, 1, 1))
            events = list(
                map(
                    json.loads,
                    (task / "environment/replay/events.jsonl").read_text().splitlines(),
                )
            )
            self.assertEqual(
                [e.get("kind", e["type"]) for e in events],
                ["start", "activity", "preference_feedback", "activity"],
            )
            self.assertEqual(
                [e["id"] for e in events[2]["payload"]["examples"]], [events[1]["id"]]
            )
            case = json.loads((task / "tests/case.json").read_text())
            self.assertEqual([w["training"] for w in case["windows"]], [True, False])
            with self.assertRaisesRegex(ValueError, "new task directory"):
                build(DATA, "demo", task)

    def test_reuse_v1_cache_releases_feedback_per_prediction(self):
        with tempfile.TemporaryDirectory() as tmp:
            cached = Path(tmp) / "cached"
            rebuilt = Path(tmp) / "rebuilt"
            build(DATA, "demo", cached)
            stream = Path("environment/replay/events.jsonl")
            current = (cached / stream).read_bytes()
            start, a, feedback_a, b, feedback_b, c = current.splitlines(keepends=True)
            batch = json.loads(feedback_b)
            batch["payload"]["examples"][:0] = json.loads(feedback_a)["payload"][
                "examples"
            ]
            legacy = start + a + b + (json.dumps(batch) + "\n").encode() + c
            (cached / stream).write_bytes(legacy)
            manifest = cached / "task.toml"
            old = tomllib.loads(manifest.read_text())["metadata"]["recording_sha256"]
            digest = hashlib.sha256(
                legacy + b"\0" + (cached / "tests/case.json").read_bytes()
            )
            manifest.write_text(manifest.read_text().replace(old, digest.hexdigest()))
            build(DATA, "demo", rebuilt, reuse_task=cached)
            self.assertEqual((rebuilt / stream).read_bytes(), current)

    def test_percentage_split_uses_whole_selected_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            task = Path(tmp) / "slice"
            build(
                ROOT / "examples/data",
                "01-kyel-snippet",
                task,
                "day-1",
                train_percent=30,
            )
            case = json.loads((task / "tests/case.json").read_text())
            self.assertEqual(list(case["days"]), ["day-1"])
            self.assertEqual(case["feedback_examples"], 1)
            self.assertEqual(
                [w["training"] for w in case["windows"]], [True] + [False] * 4
            )
