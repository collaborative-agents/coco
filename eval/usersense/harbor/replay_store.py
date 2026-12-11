"""Host-side mirror of events delivered and predictions accepted by the replay service."""

import base64
import json
import sqlite3


class ReplayStore:
    def __init__(self, path):
        # Refuse accidental reuse of another trial's history.
        path.touch(exist_ok=False)
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            PRAGMA foreign_keys = ON;
            CREATE TABLE trigger (
                seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL,
                kind TEXT NOT NULL, day TEXT, payload TEXT NOT NULL
            );
            CREATE TABLE frame (
                trigger_id TEXT REFERENCES trigger(id), ordinal INTEGER, metadata TEXT,
                jpeg BLOB NOT NULL, PRIMARY KEY(trigger_id, ordinal)
            );
            CREATE TABLE feedback (
                release_id TEXT REFERENCES trigger(id), example_id TEXT, label TEXT NOT NULL,
                PRIMARY KEY(release_id, example_id)
            );
            CREATE TABLE feedback_trigger (
                release_id TEXT, example_id TEXT, trigger_id TEXT REFERENCES trigger(id),
                PRIMARY KEY(release_id, example_id, trigger_id),
                FOREIGN KEY(release_id, example_id) REFERENCES feedback
            );
            CREATE INDEX feedback_by_trigger ON feedback_trigger(trigger_id);
            CREATE TABLE prediction (trigger_id TEXT PRIMARY KEY REFERENCES trigger(id), reply TEXT NOT NULL);
        """)

    def deliver(self, event):
        # Store image bytes once and keep the foreground record readable.
        payload = dict(event.get("payload", {}))
        frames = []
        if event.get("kind") == "activity":
            activity = payload["activity"].copy()
            single = activity.pop("screen", None)
            frames = activity.pop("screens", []) or ([single] if single else [])
            payload["activity"] = activity
        labels = (
            payload.pop("examples", [])
            if event.get("kind") == "preference_feedback"
            else []
        )
        record = {**event, "payload": payload}
        with self.db:
            self.db.execute(
                "INSERT INTO trigger(id,kind,day,payload) VALUES (?,?,?,?)",
                (
                    event["id"],
                    event.get("kind", event["type"]),
                    event.get("day"),
                    json.dumps(record),
                ),
            )
            for i, frame in enumerate(frames):
                metadata = frame.copy()
                data = base64.b64decode(metadata.pop("jpeg_base64"), validate=True)
                self.db.execute(
                    "INSERT INTO frame VALUES (?,?,?,?)",
                    (event["id"], i, json.dumps(metadata), data),
                )
            for label in labels:
                key = (event["id"], label["id"])
                self.db.execute(
                    "INSERT INTO feedback VALUES (?,?,?)", (*key, json.dumps(label))
                )
                self.db.executemany(
                    "INSERT INTO feedback_trigger VALUES (?,?,?)",
                    [(*key, trigger_id) for trigger_id in label["trigger_ids"]],
                )

    def accept(self, reply):
        if reply and reply["type"] == "prediction":
            with self.db:
                self.db.execute(
                    "INSERT INTO prediction VALUES (?,?)",
                    (reply["trigger_id"], json.dumps(reply)),
                )

    def close(self):
        self.db.close()
