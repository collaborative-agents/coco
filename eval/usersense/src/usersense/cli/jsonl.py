"""Drive a JSONL adapter through a sequence of activities and an optional final question."""

import asyncio
import json
import os

from usersense.models.events import replay_event
from usersense.models.replies import AdapterError, Answer, validate_reply
from usersense.protocol import AgentSession


async def run_agent(
    session: AgentSession,
    command,
    timeout,
    *,
    question=None,
    store=None,
    agent_dir=None,
):
    """Connect one subprocess to a session and optionally ask a final question."""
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

    async def exchange(event, expected):
        await send(event)
        try:
            line = await worker.stdout.readline()
        except ValueError as exc:
            raise AdapterError(
                "invalid_output", "Adapter reply exceeds 64 KiB"
            ) from exc
        if not line:
            raise AdapterError("worker_exit", f"Adapter exited before {expected}")
        try:
            reply = json.loads(line)
        except (ValueError, UnicodeDecodeError) as exc:
            raise AdapterError(
                "invalid_output", f"Expected a JSONL {expected} reply"
            ) from exc
        return reply

    try:
        async with asyncio.timeout(timeout):
            while True:
                batch = session.current()
                for event in batch["events"]:
                    if event.get("kind") == "preference_feedback":
                        await send(event)
                        continue
                    expected = "ready" if event["type"] == "start" else "prediction"
                    reply = await exchange(event, expected)
                    session.submit(reply)
                    if store:
                        store.accept(reply)
                if batch["done"]:
                    break
            answer = None
            if question is not None:
                reply = validate_reply(
                    question["id"], await exchange(question, "answer"), Answer
                )
                answer = reply.model_dump(exclude_unset=True)
            worker.stdin.close()
            if await worker.stdout.read(1):
                raise AdapterError("invalid_output", "Unexpected output after replay")
            if await worker.wait():
                raise AdapterError(
                    "worker_exit", f"Adapter exited with code {worker.returncode}"
                )
        return answer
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
