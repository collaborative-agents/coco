"""Single-trial replay sidecar. Only this process can advance the recording."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from usersense.env import UserSenseEnv
from usersense.models.replies import AdapterError
from usersense.protocol import AgentSession, recorded_activities


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/events":
            self.respond(200, self.server.session.current())
        elif self.path == "/health":
            self.respond(200, {"ok": True})
        else:
            self.respond(404, {"error": "Unknown endpoint"})

    def do_POST(self):
        if self.path != "/reply":
            self.respond(404, {"error": "Unknown endpoint"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                raise ValueError("Replies must be 1 to 65536 bytes")
            reply = json.loads(self.rfile.read(size))
        except ValueError as exc:
            self.respond(400, {"error": str(exc)})
            return
        try:
            batch = self.server.session.submit(reply)
        except AdapterError as exc:
            self.respond(400, {"error": str(exc)})
            return
        except (RuntimeError, ValueError, KeyError, IndexError, TypeError):
            self.respond(500, {"error": "Replay evaluation failed"})
            return
        self.respond(200, batch)


if __name__ == "__main__":
    case = json.loads(Path("case.json").read_text())
    profile = case["profile"]
    with (
        UserSenseEnv(
            case, lambda: recorded_activities(Path("events.jsonl"), profile)
        ) as env,
        Path("/trial/decisions.jsonl").open("x") as journal,
        HTTPServer(("", 8000), Handler) as server,
    ):
        server.session = AgentSession(env, profile, journal)
        server.serve_forever()
