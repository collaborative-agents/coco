"""Replay one person's already visibility-filtered Teamily timeline."""

import json

from .opportunities import load_windows, rows


def _card(op, person, event_windows):
    tasks = op["candidate_tasks"]
    rubric = op["rubric"]
    allowed = {
        goal
        for route in rubric["deliveries"]
        if route["channel_id"] == f"dm:{person}" and person in route["recipient_ids"]
        for goal in route["candidate_ids"]
    }
    if any(task["id"] not in allowed for task in tasks):
        raise ValueError(f"Unsupported delivery for {op['opportunity_id']}")
    constraints = []
    for rule in rubric.get("constraints", []):
        if (
            rule["kind"] != "resolved"
            or "until_event_id" in rule
            or rule.get("recipient_ids")
        ):
            raise ValueError("Expected an unconditional Teamily resolution")
        event_id = rule["from_event_id"]
        if event_id not in event_windows:
            raise ValueError(f"Unknown resolution event {event_id}")
        constraints.append(
            {
                "kind": "resolved",
                "from_window_id": event_windows[event_id],
                "reason": rule["reason"],
            }
        )
    urgency = op["urgency"].replace(" ", "_")
    if urgency not in ("now", "can_wait"):
        raise ValueError(f"Unknown urgency {urgency}")
    return {
        "anchors": op["windows"],
        "issue": op["issue"],
        "urgency": urgency,
        "candidates": [t["goal"] for t in tasks],
        "candidate_ids": [t["id"] for t in tasks],
        "opportunity_id": op["opportunity_id"],
        "shared_opportunity_id": op.get("shared_opportunity_id"),
        "source": op.get("source"),
        "rubric": {**rubric, "constraints": constraints},
        "start_ns": op["start_ns"],
        "deadline_ns": op["end_ns"] if urgency == "now" else None,
    }


def teamily_days(subject, day):
    index = json.loads((subject / "index.json").read_text())
    snapshot = json.loads((subject / "snapshot/snapshot.json").read_text())
    person = index["supported_person"]
    if snapshot["supported_person"]["id"] != person:
        raise ValueError("Snapshot and index disagree on supported person")

    # Resolve references across days before slicing. No event content from
    # another day is copied into a decision or a judge constraint.
    event_windows = {}
    seen = set()
    records = []
    previous = -1
    for entry in index["days"]:
        name = f"day-{entry['day']}"
        windows = load_windows(subject / entry["proactive_support_steps"])
        if seen.intersection(windows):
            raise ValueError("Teamily window IDs must be unique across days")
        seen.update(windows)
        events = iter(rows(subject / entry["events"]))
        event = next(events, None)
        points = []
        offset = (entry["day"] - 1) * 86_400_000
        for key, window in windows.items():
            start, end = window["start_ns"], window["end_ns"]
            if start < previous or end <= start:
                raise ValueError(f"Invalid window order at {key}")
            batch = []
            while event is not None and event["session_time_ns"] < end:
                if (
                    event["session_time_ns"] < max(start, previous)
                    or event["event_id"] in event_windows
                ):
                    raise ValueError(f"Duplicate or out-of-order event in {key}")
                previous = event["session_time_ns"]
                event_windows[event["event_id"]] = key
                batch.append(event)
                event = next(events, None)
            previous = end
            points.append(
                {
                    "type": "trigger",
                    "kind": "activity",
                    "source": "teamily",
                    "id": f"{subject.name}/{name}/{key}",
                    "day": name,
                    "day_start_offset_ms": offset,
                    "at_ms": (end + 999_999) // 1_000_000 - offset,
                    "payload": {
                        "boundary": "support_window",
                        "start_ns": start,
                        "end_ns": end,
                        "start_ms": start // 1_000_000 - offset,
                        "activity": {"supported_person": person, "events": batch},
                    },
                }
            )
        if event is not None:
            raise ValueError(f"Uncovered events on {name}")
        if windows and (not day or name == day):
            records.append(
                (name, windows, points, subject / entry["proactive_opportunities"])
            )

    def days():
        for name, windows, points, path in records:
            cards = [_card(op, person, event_windows) for op in rows(path)]
            positive = {
                k for k, w in windows.items() if w["final_need_support"] == "yes"
            }
            if {k for c in cards for k in c["anchors"]} != positive:
                raise ValueError(
                    f"Opportunity anchors disagree with positive windows on {name}"
                )
            yield name, windows, points, cards, [], []

    return snapshot, days()
