"""Drive a JSONL adapter through a sequence of activities and an optional final question."""

import asyncio
import json

from usersense.models.events import replay_event
from usersense.models.replies import (
    AdapterError,
    Answer,
    Prediction,
    Ready,
    validate_reply,
)


def preference_feedback(training):
    """Reveal support annotations only after the corresponding activity predictions."""
    examples = []
    for event, ref in training:
        if ref is None:
            continue
        example = {
            "id": ref["trigger_id"],
            "day": event["day"],
            "at_ms": event["at_ms"],
            "trigger_ids": [event["id"]],
            "worth_raising": ref["worth_raising"],
            "candidate_tasks": ref.get("candidate_tasks", []),
        }
        if "urgency" in ref:
            example["urgency"] = ref["urgency"]
        examples.append(example)
    if examples:
        last = training[-1][0]
        return {
            "type": "trigger",
            "kind": "preference_feedback",
            "source": "evaluator",
            "id": last["id"] + "/preference_feedback",
            "day": last["day"],
            "day_start_offset_ms": last["day_start_offset_ms"],
            "at_ms": last["at_ms"],
            "payload": {"examples": examples},
        }
    return None


async def replay(command, activities, question, modalities, timeout):
    """Return activity predictions and the optional final answer from one agent session."""
    start = {
        "type": "start",
        "version": 1,
        "id": "start-1",
        "modalities": modalities,
    }
    try:
        worker = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
        )
    except OSError as exc:
        raise AdapterError(
            "worker_exit", f"Could not start {command[0]}: {exc}"
        ) from exc

    async def send(event):
        message = replay_event.validate_python(event)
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
            await exchange(start, Ready)
            predictions = []
            known_workflows = set()
            for activity in activities:
                if activity["kind"] == "preference_feedback":
                    await send(activity)
                    continue
                pred = await exchange(activity, Prediction)
                pred.register_workflow(known_workflows)
                predictions.append(pred.model_dump(exclude_unset=True))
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
        return predictions, answer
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
