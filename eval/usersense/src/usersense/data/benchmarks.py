"""Offline benchmark projections into UserSense days, activities and private cards."""

import json
from collections import defaultdict
from decimal import Decimal

OSWORLD = "osworld-persona"
SINGLE_PERSONA = ("proactiveagent", "pitch", "pare")
BENCHMARKS = (*SINGLE_PERSONA, "knowu", OSWORLD)
DATASETS = ("desktop", "teamily", *BENCHMARKS)


def _sources(subject, dataset):
    root = subject.parent
    if dataset == "knowu":
        return [subject.with_suffix(".json")]
    if subject.name != dataset:
        raise ValueError(f"{dataset} uses one persona. Select a recording by day.")
    if dataset == "pare":
        manifest = root / "full.txt"
        if not manifest.is_file():
            raise ValueError(
                f"Missing {manifest}. Run scripts/export_pare.py in the PARE environment first."
            )
        ids = manifest.read_text().splitlines()
        rows = [
            json.loads(line) for line in (root / "full.jsonl").read_text().splitlines()
        ]
        if (
            len(ids) != 143
            or len(set(ids)) != 143
            or [r["scenario_id"] for r in rows] != ids
        ):
            raise ValueError("Expected all 143 PARE scenarios in full.txt order")
        return rows
    if dataset == "pitch":
        groups = defaultdict(list)
        for row in json.loads((root / "pitch-benchmark-data.json").read_text()):
            groups[row["conversation_id"]].append(row)
        return groups.values()
    return [p for p in sorted(root.glob("*.json")) if p.name != "splits.json"]


def _card(anchors, candidates):
    if (
        not anchors
        or not isinstance(candidates, list)
        or not candidates
        or not all(isinstance(s, str) and s.strip() for s in candidates)
    ):
        raise ValueError("Invalid benchmark target")
    return {
        "anchors": [str(i) for i in anchors],
        "candidates": candidates,
        "urgency": "now",
    }


def _proactive(path):
    activities, cards = [], []
    for i, row in enumerate(json.loads(path.read_text()), 1):
        obs = row["observation"]
        activities.append(
            (Decimal(obs["time"]), {"time": obs["time"], "event": obs["event"]})
        )
        tasks = row["agent_response"]["candidate_task"]
        if row["task_status"] is True and tasks:
            cards.append(_card([i], tasks))
    return activities, cards


def _pitch(items):
    first = items[0]
    turns = first["turns"]
    activities = [
        (
            i,
            {
                "topic": first["topic"],
                "speaker": t["speaker"],
                "text": t["text"],
                "turn_number": i,
            },
        )
        for i, t in enumerate(turns, 1)
    ]
    cards = []
    for item in items:
        if item["turns"] != turns or any(
            t["turn_number"] != i for i, t in enumerate(turns, 1)
        ):
            raise ValueError("Inconsistent PITCH transcript")
        truth = item["ground_truth"]
        if truth["do_not_surface"]:
            continue
        anchors = set()
        for lo, hi in truth["acceptable_windows"]:
            if not 1 <= lo <= hi <= len(turns):
                raise ValueError("Invalid PITCH window")
            anchors.update(range(lo, hi + 1))
        cards.append(_card(sorted(anchors), [item["neutralized_ideal_response"]]))
    return activities, cards


def _pare(row):
    activities, cards = [], []
    for i, window in enumerate(row["windows"], 1):
        time = window["time"]
        if not window["events"] or (activities and time <= activities[-1][0]):
            raise ValueError(f"Invalid PARE window {i} in {row['scenario_id']}")
        # Only observable app activity is public. Even the scenario name can
        # disclose the intended intervention.
        activities.append((time, {"events": window["events"]}))
        for proposal in window["proposals"]:
            cards.append({**_card([i], [proposal]), "source": row["scenario_id"]})
    if not cards:
        raise ValueError(f"Missing reference proposals in {row['scenario_id']}")
    return activities, cards


def _knowu(path):
    from .knowu import routines

    activities, cards = [], []
    for i, (task, scene, candidate) in enumerate(routines(path), 1):
        activities.append((i, {"scene": scene}))
        if candidate:
            cards.append({**_card([i], [candidate]), "source": task})
    return activities, cards


def activity_event(dataset, persona, n, key, start, end, activity):
    name = f"day-{n}"
    offset = (n - 1) * 86_400_000
    return {
        "type": "trigger",
        "kind": "activity",
        "source": dataset,
        "id": f"{persona}/{name}/{key}",
        "day": name,
        "day_start_offset_ms": offset,
        "at_ms": end,
        "payload": {
            "boundary": "support_window",
            "start_ms": start,
            "start_ns": (offset + start) * 1_000_000,
            "end_ns": (offset + end) * 1_000_000,
            "activity": activity,
        },
    }


def benchmark_days(subject, dataset, day):
    loaders = {
        "proactiveagent": _proactive,
        "pitch": _pitch,
        "pare": _pare,
        "knowu": _knowu,
    }
    try:
        # Number the full dataset before selecting a day.
        for n, source in enumerate(_sources(subject, dataset), 1):
            name = f"day-{n}"
            if day and day != name:
                continue
            activities, cards = loaders[dataset](source)
            if not activities:
                raise ValueError(f"Empty recording in {subject.name}/{name}")
            points, windows = [], {}
            previous = 0
            for i, (time, activity) in enumerate(activities, 1):
                # Give the first observation one second and break timestamp ties.
                end = max(previous + 1, int((time - activities[0][0]) * 1000) + 1000)
                key = str(i)
                windows[key] = {}
                points.append(
                    activity_event(
                        dataset, subject.name, n, key, previous, end, activity
                    )
                )
                previous = end
            yield name, windows, points, cards, [], []
    except (KeyError, TypeError, IndexError, ArithmeticError) as exc:
        raise ValueError(
            f"Invalid or missing {dataset} recording {subject}: {exc}"
        ) from exc
