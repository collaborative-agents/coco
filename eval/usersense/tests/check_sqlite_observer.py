"""Exercise the candidate and factual journal together without a model endpoint."""

import base64
import json
import runpy
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
Candidate = runpy.run_path(str(ROOT / "examples/sqlite_observer.py"))["Candidate"]
Store = runpy.run_path(str(ROOT / "harbor/replay_store.py"))["ReplayStore"]


class SqliteObserverTest(unittest.TestCase):
    def test_configurable_query_budget(self):
        for budget in (0, 4):
            with self.subTest(budget=budget), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                choices = []

                def model(name, instruction, context, images, *, choices=choices):
                    schema = json.loads(instruction.split("Return JSON matching ")[1])
                    can_query = "Query" in schema["$defs"]
                    choices.append(can_query)
                    reply = (
                        {"action": "query", "sql": "SELECT 1"}
                        if can_query
                        else {
                            "action": "silent",
                            "summary": "Reading",
                            "workflow": None,
                        }
                    )
                    return json.dumps(reply), {}

                with (
                    closing(Store(root / "replay.sqlite")) as store,
                    closing(
                        Candidate(root, "test", model, max_queries_per_window=budget)
                    ) as agent,
                ):
                    event = {
                        "type": "trigger",
                        "id": "w",
                        "kind": "activity",
                        "payload": {"activity": {"app": "editor"}},
                    }
                    store.deliver(event)
                    self.assertEqual(agent.predict(event)["support"], [])
                    self.assertEqual(choices, [True] * budget + [False])

    def test_history_feedback_reads_and_versioned_edits(self):
        jpeg = b"\xff\xd8\xfftest"
        requests = []
        answers = iter(
            [
                {
                    "action": "silent",
                    "summary": "Editing",
                    "workflow": {"id": "w", "goal": "Edit"},
                    "memory_edit": {"key": "doc", "value": "draft"},
                },
                {
                    "action": "query",
                    "sql": "SELECT f.jpeg,json_extract(l.label,'$.worth_raising') FROM replay.frame f JOIN replay.feedback_trigger t USING(trigger_id) JOIN replay.feedback l USING(release_id,example_id) WHERE f.ordinal=0",
                },
                {
                    "action": "offer",
                    "tasks": ["Review draft"],
                    "urgency": "can_wait",
                    "summary": "Review",
                    "workflow": {"id": "w", "goal": "Edit"},
                    "memory_edit": {"key": "doc", "value": "review"},
                },
                {
                    "action": "silent",
                    "summary": "Done",
                    "workflow": None,
                    "memory_edit": {"key": "doc", "value": None},
                },
            ]
        )

        def model(name, instruction, context, images):
            requests.append((json.loads(json.dumps(context)), list(images)))
            return json.dumps(next(answers)), {"total_tokens": 42}

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with (
                closing(Store(root / "replay.sqlite")) as store,
                closing(Candidate(root, "router", model)) as agent,
            ):
                with self.assertRaises(sqlite3.OperationalError):
                    agent.db.execute("DELETE FROM replay.trigger")
                for i, tid in enumerate("abc"):
                    event = {
                        "type": "trigger",
                        "id": tid,
                        "day": "day-1",
                        "kind": "activity",
                        "payload": {
                            "activity": {
                                "app": "editor",
                                "screens": [
                                    {
                                        "frame_index": i,
                                        "jpeg_base64": base64.b64encode(jpeg).decode(),
                                    }
                                ],
                            }
                        },
                    }
                    store.deliver(event)
                    if tid == "a":
                        self.assertEqual(
                            agent.query("SELECT count(*) FROM replay.feedback", 0)[0][
                                "rows"
                            ],
                            [[0]],
                        )
                    reply = agent.predict(event)
                    self.assertEqual(agent.predict(event), reply)
                    if tid == "a":
                        self.assertEqual(agent.context(100)["memory"], [])
                    if tid == "b":
                        self.assertEqual(
                            reply["support"],
                            [{"tasks": ["Review draft"], "urgency": "can_wait"}],
                        )
                    store.accept(reply)
                    if tid == "a":
                        store.deliver(
                            {
                                "type": "trigger",
                                "kind": "preference_feedback",
                                "id": "feedback",
                                "payload": {
                                    "examples": [
                                        {
                                            "id": "label",
                                            "trigger_ids": ["a"],
                                            "worth_raising": True,
                                        }
                                    ]
                                },
                            }
                        )
                self.assertEqual(len(requests), 4)
                self.assertEqual(requests[0][1], [jpeg])
                self.assertEqual(requests[2][1], [jpeg, jpeg])
                self.assertEqual(requests[0][0]["released_feedback_for_app"], [])
                self.assertTrue(
                    requests[1][0]["released_feedback_for_app"][0]["worth_raising"]
                )
                self.assertEqual(requests[1][0]["memory"][0]["value"], "draft")
                self.assertEqual(requests[3][0]["memory"][0]["value"], "review")
                self.assertEqual(agent.context(100)["memory"], [])
                self.assertEqual(
                    requests[2][0]["queries"][0]["result"]["rows"],
                    [[{"image_index": 1}, 1]],
                )
                for sql in (
                    "DELETE FROM observation",
                    "DELETE FROM replay.feedback",
                    "ATTACH ':memory:' AS other",
                    "PRAGMA query_only=OFF",
                    "SELECT 1; SELECT 2",
                    "SELECT no_such_column",
                ):
                    self.assertIn("error", agent.query(sql, 0)[0])
                self.assertEqual(
                    agent.query(
                        "WITH x AS (SELECT * FROM observation) SELECT COUNT(*) FROM x",
                        0,
                    )[0]["rows"],
                    [[3]],
                )
                self.assertEqual(
                    store.db.execute("SELECT count(*) FROM prediction").fetchone()[0], 3
                )

                events = [
                    (kind, json.loads(data))
                    for kind, data in agent.trace.db.execute(
                        "SELECT kind,data FROM event WHERE trigger_id='b' ORDER BY seq"
                    )
                ]
                self.assertEqual(
                    [kind for kind, _ in events],
                    [
                        "model_request",
                        "model_response",
                        "sql_request",
                        "sql_result",
                        "model_request",
                        "model_response",
                        "prediction",
                        "cached_prediction",
                    ],
                )
                self.assertEqual(json.loads(events[4][1]["user_text"]), requests[2][0])
                self.assertEqual(len(events[4][1]["images"]), 2)
                self.assertEqual(events[1][1]["metrics"]["total_tokens"], 42)
                self.assertEqual(
                    agent.trace.db.execute("SELECT jpeg FROM image").fetchall(),
                    [(jpeg,)],
                )
                self.assertIn("error", agent.query("SELECT * FROM trace.event", 0)[0])

    def test_failed_attempt_survives_close(self):
        helpers = runpy.run_path(str(ROOT / "examples/sqlite_observer.py"))

        def invalid(prompt_model, prompt, context, images):
            return "malformed JSON", {}

        def failed(*args):
            raise ConnectionError("model endpoint unavailable")

        with tempfile.TemporaryDirectory() as folder:
            trace = helpers["DecisionTrace"](Path(folder) / "trace.sqlite")
            with closing(trace.db):
                for call, error in [(invalid, ValueError), (failed, ConnectionError)]:
                    with self.assertRaises(error):
                        helpers["ask"](
                            call,
                            "model",
                            "route",
                            helpers["DECISION"],
                            {},
                            [],
                            trace,
                            "w",
                            1,
                        )
            with closing(sqlite3.connect(Path(folder) / "trace.sqlite")) as db:
                counts = dict(
                    db.execute("SELECT kind,count(*) FROM event GROUP BY kind")
                )
                self.assertEqual(
                    counts,
                    {
                        "model_request": 4,
                        "model_response": 3,
                        "validation_error": 3,
                        "model_error": 1,
                    },
                )
