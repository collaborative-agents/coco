"""OSWorld-Persona test sessions with labeled training history."""

import base64
import json
from collections import defaultdict
from io import BytesIO

from .benchmarks import OSWORLD, activity_event


def _ms(timestamp):
    minutes, seconds = map(int, timestamp.split(":"))
    if minutes < 0 or not 0 <= seconds < 60:
        raise ValueError(f"Invalid OSWorld timestamp {timestamp}")
    return (60 * minutes + seconds) * 1000


def _sessions(subject, split):
    path = subject / split / "annotations.json"
    groups = defaultdict(list)
    for row in json.loads(path.read_text()):
        if len(row["timestamps"]) != 2:
            raise ValueError(f"Expected two OSWorld timestamps in {path}")
        if row["want_support"] not in ("yes", "no"):
            raise ValueError(f"Invalid want_support in {path}")
        groups[row["session"]].append(row)
    for rows in groups.values():
        yield sorted(rows, key=lambda r: _ms(r["timestamps"][-1]))


def _observation(row):
    return {k: row[k] for k in ("session", "timestamps", "summarized_observation")}


def history(subject):
    return [
        {**_observation(row), "want_support": row["want_support"]}
        for session in _sessions(subject, "train")
        for row in session
    ]


def days(subject, day):
    try:
        for n, rows in enumerate(_sessions(subject, "test"), 1):
            name = f"day-{n}"
            if day and name != day:
                continue
            windows, points, cards = {}, [], []
            previous = 0
            for i, row in enumerate(rows, 1):
                start, end = map(_ms, row["timestamps"])
                if start < previous or end <= start:
                    raise ValueError(f"Invalid OSWorld interval at {name}/{i}")
                previous = end
                key = str(i)
                windows[key] = {}
                # Persona directory names reveal preferences. Keep them private.
                points.append(
                    activity_event(
                        OSWORLD, OSWORLD, n, key, start, end, _observation(row)
                    )
                )
                if row["want_support"] == "yes":
                    intent = row["user_intent"]
                    targets = [intent] if isinstance(intent, str) else intent
                    if (
                        not isinstance(targets, list)
                        or not targets
                        or not all(isinstance(t, str) and t.strip() for t in targets)
                    ):
                        raise ValueError(f"Missing OSWorld intent at {name}/{i}")
                    context = "\n".join(row["required_context_for_support"])
                    cards.append(
                        {
                            "anchors": [key],
                            "urgency": "now",
                            "candidates": [
                                f"Help with the following intent: {t}" for t in targets
                            ],
                            "issue": f"{row['rationale']}\nRequired context: {context}",
                        }
                    )
            yield name, windows, points, cards, [], []
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError(f"Invalid OSWorld annotations for {subject}: {exc}") from exc


def _frame(root, path, timestamp, index):
    from PIL import Image

    source = (root / path).resolve()
    if (
        not source.is_relative_to((root / "images").resolve())
        or source.suffix != ".png"
    ):
        raise ValueError(f"Invalid OSWorld image path {path}")
    with Image.open(source, formats=["PNG"]) as image:
        image.thumbnail((1280, 1280))
        buffer = BytesIO()
        image.convert("RGB").save(buffer, "JPEG", quality=90)
    return {
        "frame_index": index,
        "session_time_ns": _ms(timestamp) * 1_000_000,
        "jpeg_base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
    }


def with_images(subject, events, latest):
    sessions = list(_sessions(subject, "test"))
    for event in events:
        day = int(event["day"].removeprefix("day-"))
        index = int(event["id"].rsplit("/", 1)[1])
        row = sessions[day - 1][index - 1]
        payload = event["payload"]
        activity = payload["activity"].copy()
        if _observation(row) != _observation(activity) or len(row["images"]) != 2:
            raise ValueError(f"Unaligned OSWorld screenshots at {event['id']}")
        frames = [
            _frame(
                subject / "test",
                row["images"][j],
                row["timestamps"][j],
                2 * (index - 1) + j,
            )
            for j in ([1] if latest else [0, 1])
        ]
        if latest:
            activity["screen"] = frames[0]
        else:
            activity["screens"] = frames
        yield {**event, "payload": {**payload, "activity": activity}}
