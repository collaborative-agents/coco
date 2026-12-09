"""Harbor external agent wrapper for a trusted local UserSense JSONL adapter."""

import asyncio
import json
import shlex
import tempfile
from pathlib import Path

from harbor.agents.base import BaseAgent


class JsonlAgent(BaseAgent):
    @staticmethod
    def name():
        return "usersense-jsonl"

    def version(self):
        return "1"

    def __init__(self, *args, command, **kwargs):
        super().__init__(*args, **kwargs)
        self.command = shlex.split(command)

    async def setup(self, environment):
        pass

    async def run(self, instruction, environment, context):
        worker = await asyncio.create_subprocess_exec(
            *self.command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
        )
        try:
            with tempfile.TemporaryDirectory() as folder:
                batch_path = Path(folder) / "events.json"
                reply_path = Path(folder) / "reply.json"
                command = "python /app/event_client.py"
                while True:
                    result = await environment.exec(
                        command=command + " > /tmp/usersense-events.json"
                    )
                    if result.return_code != 0:
                        raise RuntimeError(f"Replay exchange failed: {result.stderr}")
                    await environment.download_file(
                        "/tmp/usersense-events.json", batch_path
                    )
                    batch = json.loads(batch_path.read_bytes())
                    for event in batch["events"]:
                        worker.stdin.write((json.dumps(event) + "\n").encode())
                        await worker.stdin.drain()
                        if event.get("kind") == "preference_feedback":
                            continue
                        line = await worker.stdout.readline()
                        if not line:
                            raise ValueError("Adapter exited before its reply")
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
