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
Store = runpy.run_path(str(ROOT / "src/usersense/data/replay_store.py"))["ReplayStore"]


class SqliteObserverTest(unittest.TestCase):
    def test_configurable_query_budget(self):
        for budget in (0, 4):
            with self.subTest(budget=budget), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                choices = []
                prompts = []

                def model(
                    name,
                    instruction,
                    context,
                    images,
                    history,
                    *,
                    choices=choices,
                    prompts=prompts,
                ):
                    prompts.append(instruction)
                    can_query = context["sql_calls_remaining"] > 0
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
                    self.assertEqual(len(set(prompts)), 1)
                    self.assertIn(f"at most {budget} SQL tool calls", prompts[0])
                    agent.call = lambda *_: ('{"action":"query","sql":"SELECT 1"}', {})
                    event["id"] = "over-budget"
                    store.deliver(event)
                    self.assertEqual(
                        agent.predict(event)["output_failure"]["kind"], "invalid_output"
                    )
                    self.assertEqual(
                        agent.trace.db.execute(
                            "SELECT count(*) FROM event WHERE trigger_id=? AND kind='sql_request'",
                            (event["id"],),
                        ).fetchone()[0],
                        budget,
                    )

    def test_freehand_pooled_budget_and_context(self):
        freehand = runpy.run_path(str(ROOT / "examples/sqlite_observer.py"))[
            "FreehandCandidate"
        ]
        reply = {"action": "silent", "summary": "Reading", "workflow": None}
        answers = iter(
            [
                {
                    **reply,
                    "memory_edit": {
                        "key": "context",
                        "value": {"note": "Check the prior draft"},
                    },
                },
                {"action": "query", "sql": "SELECT label FROM replay.feedback"},
                {
                    "action": "query",
                    "sql": "SELECT 42",
                    "timeout_seconds": 3,
                    "clear_query_history": True,
                },
                {
                    **reply,
                    "memory_edit": {"key": "context", "value": None},
                    "compact_to": "Remember the draft",
                },
                reply,
            ]
        )
        requests = []

        histories = []

        def model(name, prompt, context, images, history):
            histories.append(list(history))
            requests.append(json.loads(json.dumps(context)))
            return json.dumps(next(answers)), {"prompt_tokens": 5}

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with (
                closing(Store(root / "replay.sqlite")) as store,
                closing(freehand(root, "test", model, total_queries=2)) as agent,
            ):
                for tid in ("a", "b", "c"):
                    event = {
                        "type": "trigger",
                        "id": tid,
                        "kind": "activity",
                        "payload": {"activity": {"app": "editor"}},
                    }
                    store.deliver(event)
                    prediction = agent.predict(event)
                    self.assertEqual(agent.predict(event), prediction)
                    store.accept(prediction)
                    if tid == "a":
                        store.deliver(
                            {
                                "type": "trigger",
                                "id": "label",
                                "kind": "preference_feedback",
                                "payload": {
                                    "examples": [
                                        {
                                            "id": "feedback",
                                            "trigger_ids": ["a"],
                                            "feedback": "Accept",
                                        }
                                    ]
                                },
                            }
                        )
                self.assertEqual(
                    [r["sql_calls_remaining"] for r in requests], [2, 2, 1, 0, 0]
                )
                note = {"context": {"note": "Check the prior draft"}}
                self.assertEqual(
                    [r["memory"] for r in requests], [{}, note, note, note, {}]
                )
                self.assertEqual(histories[0], [])
                self.assertIn("Reading", histories[1][-1]["content"])
                self.assertIn("SELECT label", histories[2][-1]["content"])
                self.assertNotIn("SELECT label", json.dumps(histories[3]))
                self.assertTrue(requests[1]["new_preference_feedback"][0]["feedback"])
                self.assertIn("Remember the draft", histories[-1][-1]["content"])
                self.assertNotIn("Check the prior draft", json.dumps(histories[-1]))
                self.assertTrue(all("recent_windows" not in r for r in requests))
                self.assertEqual(json.loads((root / "memory.json").read_text()), {})
                self.assertIn(
                    "feedback", requests[2]["queries"][0]["result"]["rows"][0][0]
                )
                self.assertEqual(
                    [q["sql"] for q in requests[3]["queries"]], ["SELECT 42"]
                )
                self.assertEqual(requests[3]["meter"]["previous_input_tokens"], 5)
                self.assertEqual(agent.query_allowance(), 0)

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
                    "sql": "SELECT f.jpeg,json_extract(l.label,'$.feedback') FROM replay.frame f JOIN replay.feedback_trigger t USING(trigger_id) JOIN replay.feedback l USING(release_id,example_id) WHERE f.ordinal=0",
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

        def model(name, instruction, context, images, history):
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
                        self.assertEqual(json.loads(agent.memory_path.read_text()), {})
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
                                            "feedback": "Accept",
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
                    requests[1][0]["released_feedback_for_app"][0]["feedback"]
                )
                self.assertEqual(requests[1][0]["memory"]["doc"], "draft")
                self.assertEqual(requests[3][0]["memory"]["doc"], "review")
                agent.sync_memory()
                self.assertEqual(json.loads(agent.memory_path.read_text()), {})
                self.assertEqual(
                    requests[2][0]["queries"][0]["result"]["rows"],
                    [[{"image_index": 1}, "Accept"]],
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

    def test_retry_and_continue_after_output_failure(self):
        service = runpy.run_path(
            str(ROOT / "harbor/template/environment/replay/service.py")
        )
        grade = runpy.run_path(str(ROOT / "harbor/template/tests/verify.py"))["grade"]
        events = [
            {
                "type": "trigger",
                "kind": "activity",
                "source": "desktop",
                "at_ms": 1,
                "day_start_offset_ms": 0,
                "id": str(i),
                "day": "day-1",
                "payload": {
                    "boundary": "support_window",
                    "start_ms": 0,
                    "activity": {"app": "Editor"},
                    "start_ns": i,
                    "end_ns": i + 1,
                },
            }
            for i in range(3)
        ]
        answers = iter(
            ["bad"] * 3
            + [ConnectionError("offline")] * 3
            + ["bad", '{"action":"silent","summary":"Reading","workflow":null}']
        )

        def model(*args):
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return answer, {}

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            journal = root / "predictions.jsonl"
            with (
                journal.open("w") as stream,
                closing(Store(root / "replay.sqlite")) as store,
                closing(Candidate(root, "test", model)) as agent,
            ):
                case = {
                    "windows": [{"event": e, "observation": ""} for e in events],
                    "days": {"day-1": {"published": [], "reviewed": [], "cards": []}},
                    "persona": "demo",
                    "profile": "foreground",
                    "reviewed_reference_available": False,
                }
                env = service["UserSenseEnv"](case, events)
                session = service["AgentSession"](env, case["profile"], stream)
                session.submit({"type": "ready", "in_reply_to": "start-1"})
                for event in events:
                    store.deliver(event)
                    reply = agent.predict(event)
                    self.assertEqual(agent.predict(event), reply)
                    session.submit(reply)
                    store.accept(reply)
                self.assertTrue(session.current()["done"])
            predictions = [
                json.loads(line) for line in journal.read_text().splitlines()
            ]
            rewards, report = grade(case, predictions)
            self.assertEqual(rewards, {"completed": 0})
            self.assertIsNone(report["proactive_support"]["reward"])
            self.assertEqual(
                [w["outcome"] for w in report["windows"]],
                ["failure", "failure", "silent"],
            )
            self.assertEqual(
                [
                    w["prediction"]["output_failure"]["kind"]
                    for w in report["windows"][:2]
                ],
                ["invalid_output", "model_error"],
            )
            with closing(sqlite3.connect(root / "trace.sqlite")) as db:
                counts = dict(
                    db.execute("SELECT kind,count(*) FROM event GROUP BY kind")
                )
                self.assertEqual(counts["model_request"], 8)
                self.assertEqual(counts["output_failure"], 2)
                self.assertEqual(counts["validation_error"], 4)
                self.assertEqual(counts["model_error"], 3)
