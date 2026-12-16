"""Drive a JSONL adapter through a sequence of activities and an optional final question."""

import asyncio
import json
import os
from itertools import chain

from usersense.metrics.proactive_support import SupportEvaluator
from usersense.models.events import replay_event
from usersense.models.replies import (
    AdapterError,
    Answer,
    Prediction,
    Ready,
    validate_reply,
)


def preference_feedback(event, verdict):
    """Only the identity of the preceding offer and its binary verdict are public."""
    tid = event["id"]
    return {
        "type": "trigger",
        "kind": "preference_feedback",
        "source": "evaluator",
        "id": tid + "/feedback",
        "day": event["day"],
        "day_start_offset_ms": event["day_start_offset_ms"],
        "at_ms": event["at_ms"],
        "payload": {
            "examples": [{"id": tid, "trigger_ids": [tid], "feedback": verdict}]
        },
    }


class Session:
    """The same action, private judgment and feedback loop for CLI and Harbor."""

    def __init__(self, events, case, journal=None):
        self.events = iter(events)
        self.evaluator = SupportEvaluator(case)
        self.journal = journal
        self.known_workflows = set()
        self.rows = []
        self.pending = next(self.events)
        if self.pending["type"] != "start" or self.pending["version"] != 2:
            raise ValueError("Expected a v2 start event")
        self.batch = [self.pending]

    def current(self):
        return {"events": self.batch, "done": self.pending is None}

    def submit(self, reply):
        if self.pending is None:
            raise AdapterError("invalid_output", "Replay is complete")
        event = self.pending
        batch = []
        if event["type"] == "start":
            validate_reply(event["id"], reply, Ready)
        else:
            pred = validate_reply(event["id"], reply, Prediction)
            known = self.known_workflows.copy()
            pred.register_workflow(known)
            row = self.evaluator.evaluate(pred.model_dump(exclude_unset=True))
            self.known_workflows = known
            self.rows.append(row)
            if self.journal:
                print(json.dumps(row), file=self.journal, flush=True)
            if row["feedback"]:
                batch.append(preference_feedback(event, row["feedback"]))
        self.pending = next(self.events, None)
        if self.pending is not None:
            if self.pending.get("kind") != "activity":
                raise ValueError("Only activity events may be replayed from disk")
            batch.append(self.pending)
        elif len(self.rows) != len(self.evaluator.case["windows"]):
            raise ValueError("Incomplete event stream")
        self.batch = batch
        return self.current()


async def replay(
    command,
    activities,
    question,
    modalities,
    timeout,
    *,
    case,
    store=None,
    journal=None,
    agent_dir=None,
):
    """Drive one JSONL process. A scored replay returns its private journal rows."""
    start = {"type": "start", "version": 2, "id": "start-1", "modalities": modalities}
    session = Session(chain([start], activities), case, journal)
    try:
        env = os.environ.copy()
        env.pop("USERSENSE_TASK_JUDGE_API_KEY", None)
        if agent_dir:
            env["USERSENSE_TRIAL_DIR"] = str(agent_dir.resolve())
        worker = await asyncio.create_subprocess_exec(
            *command,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        raise AdapterError(
            "worker_exit", f"Could not start {command[0]}: {exc}"
        ) from exc

    async def send(event):
        message = replay_event.validate_python(event)
        if store:
            store.deliver(event)
        worker.stdin.write(
            (message.model_dump_json(exclude_unset=True) + "\n").encode()
        )
        await worker.stdin.drain()

    async def exchange(event, model):
        await send(event)
        try:
            line = await worker.stdout.readline()
        except ValueError as exc:
            raise AdapterError(
                "invalid_output", "Adapter reply exceeds 64 KiB"
            ) from exc
        if not line:
            raise AdapterError(
                "worker_exit", f"Adapter exited before {model.__name__.lower()}"
            )
        try:
            reply = json.loads(line)
        except (ValueError, UnicodeDecodeError) as exc:
            raise AdapterError(
                "invalid_output", f"Expected a JSONL {model.__name__.lower()} reply"
            ) from exc
        return validate_reply(event["id"], reply, model)

    try:
        async with asyncio.timeout(timeout):
            while True:
                batch = session.current()
                for event in batch["events"]:
                    if event.get("kind") == "preference_feedback":
                        await send(event)
                        continue
                    model = Ready if event["type"] == "start" else Prediction
                    reply = (await exchange(event, model)).model_dump(
                        exclude_unset=True
                    )
                    session.submit(reply)
                    if store:
                        store.accept(reply)
                if batch["done"]:
                    break
            answer = None
            if question is not None:
                reply = await exchange(question, Answer)
                answer = reply.model_dump(exclude_unset=True)
            worker.stdin.close()
            if await worker.stdout.read(1):
                raise AdapterError("invalid_output", "Unexpected output after replay")
            if await worker.wait():
                raise AdapterError(
                    "worker_exit", f"Adapter exited with code {worker.returncode}"
                )
        return session.rows, answer
    except TimeoutError as exc:
        raise AdapterError("timeout", f"Adapter exceeded {timeout:g} seconds") from exc
    except (BrokenPipeError, ConnectionResetError) as exc:
        raise AdapterError("worker_exit", "Adapter closed its input early") from exc
    finally:
        if worker.returncode is None:
            try:
                worker.kill()
            except ProcessLookupError:
                pass
            # Drain buffered output so the transport can close even for a noisy adapter.
            await worker.communicate()
