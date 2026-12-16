"""Harbor external agent wrapper for a trusted local UserSense JSONL adapter."""

import asyncio
import json
import os
import shlex
import tempfile
from contextlib import closing, nullcontext
from pathlib import Path

from harbor.agents.base import BaseAgent
from usersense.data.replay_store import ReplayStore


class JsonlAgent(BaseAgent):
    @staticmethod
    def name():
        return "usersense-jsonl"

    def version(self):
        return "1"

    def __init__(self, *args, command, sqlite_context=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.command = shlex.split(command)
        self.sqlite_context = str(sqlite_context).lower() == "true"

    async def setup(self, environment):
        pass

    async def run(self, instruction, environment, context):
        if self.sqlite_context:
            self.logs_dir.mkdir(parents=True, exist_ok=True)
            store_context = closing(ReplayStore(self.logs_dir / "replay.sqlite"))
        else:
            store_context = nullcontext(None)
        with store_context as store:
            await self._replay(environment, store)

    async def _replay(self, environment, store):
        worker = await asyncio.create_subprocess_exec(
            *self.command,
            env={
                **{
                    k: v
                    for k, v in os.environ.items()
                    if k != "USERSENSE_TASK_JUDGE_API_KEY"
                },
                **(
                    {"USERSENSE_TRIAL_DIR": str(self.logs_dir.resolve())}
                    if store
                    else {}
                ),
                "USERSENSE_MEMORY_DIR": str(self.logs_dir / "preference_memory"),
            },
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            with tempfile.TemporaryDirectory() as folder:
                batch_path = Path(folder) / "events.json"
                reply_path = Path(folder) / "reply.json"
                command = "python /app/event_client.py"
                pending_reply = None
                while True:
                    result = await environment.exec(
                        command=command + " > /tmp/usersense-events.json"
                    )
                    if result.return_code != 0:
                        raise RuntimeError(f"Replay exchange failed: {result.stderr}")
                    if store:
                        store.accept(pending_reply)
                    pending_reply = None
                    await environment.download_file(
                        "/tmp/usersense-events.json", batch_path
                    )
                    batch = json.loads(batch_path.read_bytes())
                    for event in batch["events"]:
                        if store:
                            store.deliver(event)
                        worker.stdin.write((json.dumps(event) + "\n").encode())
                        await worker.stdin.drain()
                        if event.get("kind") == "preference_feedback":
                            continue
                        line = await worker.stdout.readline()
                        if not line:
                            raise ValueError("Adapter exited before its reply")
                        if store:
                            pending_reply = json.loads(line)
                        reply_path.write_bytes(line)
                        await environment.upload_file(
                            reply_path, "/tmp/usersense-reply.json"
                        )
                    if batch["done"]:
                        break
                    command = "python /app/event_client.py /tmp/usersense-reply.json"
            worker.stdin.close()
            if await worker.stdout.read(1) or await worker.wait():
                raise ValueError("Adapter failed to exit cleanly at end of replay")
        finally:
            if worker.returncode is None:
                try:
                    worker.kill()
                except ProcessLookupError:
                    pass
                await worker.communicate()
