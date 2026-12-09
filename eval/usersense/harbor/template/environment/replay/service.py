"""Single-trial replay sidecar. Only this process can advance the recording."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from usersense.models.replies import AdapterError, Prediction, Ready, validate_reply


class Session:
    def __init__(self, events, journal):
        self.events = iter(events)
        self.journal = journal
        self.known_workflows = set()
        self.advance()

    def advance(self):
        self.batch = []
        self.pending = None
        for event in self.events:
            self.batch.append(event)
            if event.get("kind") != "preference_feedback":
                self.pending = event
                break

    def current(self):
        return {"events": self.batch, "done": self.pending is None}

    def submit(self, reply):
        if self.pending is None:
            raise AdapterError("invalid_output", "Replay is complete")
        if self.pending["type"] == "start":
            validate_reply(self.pending["id"], reply, Ready)
        else:
            prediction = validate_reply(self.pending["id"], reply, Prediction)
            prediction.register_workflow(self.known_workflows)
            print(
                prediction.model_dump_json(exclude_unset=True),
                file=self.journal,
                flush=True,
            )
        self.advance()
        return self.current()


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
            batch = self.server.session.submit(reply)
        except (ValueError, AdapterError) as exc:
            self.respond(400, {"error": str(exc)})
            return
        self.respond(200, batch)


if __name__ == "__main__":
    with (
        Path("events.jsonl").open() as events,
        Path("/trial/predictions.jsonl").open("x") as journal,
    ):
        with HTTPServer(("", 8000), Handler) as server:
            server.session = Session(map(json.loads, events), journal)
            server.serve_forever()
