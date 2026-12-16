"""Exercise the actual SQLite adapter and semantic judge with a local HTTP stub."""

import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from usersense.cli.persona import run_trial
from usersense.data.trajectory import prepare
from usersense.metrics.report import grade
from usersense.prompts.proactive_support import SYSTEM_PROMPT

ROOT = Path(__file__).resolve().parents[1]


class BinaryReplayTest(unittest.TestCase):
    def test_persistent_session(self):
        contexts = []
        requests = []
        judgments = []

        class Stub(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                messages = body["messages"]
                if messages[0]["content"] == SYSTEM_PROMPT:
                    judgments.append(json.loads(messages[-1]["content"]))
                    answer = {
                        "card": 1,
                        "candidate": 1,
                        "exception": None,
                        "reason": "Private reason",
                        "reward": -0.5 if judgments[-1]["credited_cards"] else 1,
                        "evidence_ids": [],
                    }
                else:
                    requests.append(messages)
                    contexts.append(json.loads(messages[-1]["content"][0]["text"]))
                    answer = {
                        "action": "silent",
                        "summary": "reading",
                        "workflow": None,
                    }
                    if len(contexts) in (1, 3, 5):
                        answer.update(
                            action="offer",
                            tasks=["Draft a comparison table"],
                            urgency="now",
                        )
                    if len(contexts) == 1:
                        answer.update(
                            memory_edit={"key": "test", "value": 1},
                            compact_to="kept summary",
                        )
                response = json.dumps(
                    {
                        "choices": [{"message": {"content": json.dumps(answer)}}],
                        "usage": {},
                    }
                ).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(response)

        with (
            tempfile.TemporaryDirectory() as tmp,
            HTTPServer(("127.0.0.1", 0), Stub) as server,
        ):
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/v1"
                folder = Path(tmp) / "trial"
                case, events = prepare(
                    ROOT / "examples/data/01-kyel-snippet",
                    "day-1",
                    task_judge={"endpoint": url, "model": "test"},
                )
                with patch.dict(
                    os.environ, OBSERVER_MODEL="test", HOSTED_VLLM_API_BASE=url
                ):
                    report = run_trial(
                        case,
                        events,
                        [
                            sys.executable,
                            str(ROOT / "examples/sqlite_observer.py"),
                            "--policy",
                            "selective",
                        ],
                        30,
                        folder,
                        True,
                    )
                self.assertEqual(len(contexts), 5)
                self.assertEqual(len(judgments), 3)
                self.assertEqual(
                    judgments[1]["activity"][0]["agent_summary"], "reading"
                )
                self.assertEqual(
                    [j["credited_cards"] for j in judgments], [[], [1], [1]]
                )
                self.assertEqual([len(j["activity"]) for j in judgments], [1, 3, 5])
                self.assertIn("kept summary", requests[1][-2]["content"])
                self.assertEqual(contexts[1]["memory"], {"test": 1})
                self.assertEqual(
                    contexts[1]["prior_offers"],
                    [[["Draft a comparison table"], "Accept"]],
                )
                self.assertEqual(
                    [r["reward"] for r in report["windows"]], [1, 0, -0.5, 0, -0.5]
                )
                self.assertEqual(
                    [
                        [v["feedback"] for v in c["new_preference_feedback"]]
                        for c in contexts
                    ],
                    [[], ["Accept"], [], ["Reject"], []],
                )
                self.assertNotIn("Private reason", json.dumps(requests))
                self.assertNotIn(
                    "comparison for the practice sheet", json.dumps(requests).lower()
                )
                db = sqlite3.connect(folder / "agent/replay.sqlite")
                try:
                    labels = [
                        json.loads(row[0])
                        for row in db.execute(
                            "SELECT label FROM feedback ORDER BY rowid"
                        )
                    ]
                finally:
                    db.close()
                self.assertEqual(
                    [x["feedback"] for x in labels], ["Accept", "Reject", "Reject"]
                )
                self.assertTrue(
                    all(set(x) == {"id", "trigger_ids", "feedback"} for x in labels)
                )
                self.assertEqual(grade(case, report["windows"])[0]["reward"], 0)
            finally:
                server.shutdown()
                thread.join()
