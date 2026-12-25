"""Minimal JSONL adapter. Remember the last app and stay quiet."""

import json
import sys


def main():
    app = None
    for line in sys.stdin:
        event = json.loads(line)
        if event["type"] == "start":
            reply = {"type": "ready", "in_reply_to": event["id"]}
        elif event["kind"] == "activity":
            app = event["payload"]["activity"].get("app")
            # A simple identity baseline groups windows by foreground app.
            workflow = {"id": app, "goal": f"Work in {app}"} if app else None
            reply = {
                "type": "prediction",
                "trigger_id": event["id"],
                "workflow": workflow,
                "support": [],
            }
        elif event["kind"] == "preference_feedback":
            continue  # This baseline stays quiet regardless of preferences.
        elif event["kind"] == "question":
            reply = {
                "type": "answer",
                "trigger_id": event["id"],
                "fields": {"app": app},
            }
        else:
            raise ValueError(f"Unsupported event: {event.get('kind')}")
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
