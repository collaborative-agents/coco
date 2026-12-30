"""Select decisions and prepare aligned private cases and public streams."""

from decimal import Decimal
from math import ceil

from usersense.data import osworld
from usersense.data.benchmarks import BENCHMARKS, OSWORLD, benchmark_days
from usersense.metrics.workflow import period_references


def prepare(
    subject,
    day=None,
    *,
    start_window=1,
    count=None,
    fraction=1,
    dataset="desktop",
    profile="foreground",
    workflow_reference=None,
    task_judge=None,
):
    """Select one episode. Only the returned events may be delivered to an agent."""
    if task_judge is not None:
        model = task_judge.get("model")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("A configured task judge requires a model")
    if start_window < 1 or (count is not None and count < 1) or not 0 < fraction <= 1:
        raise ValueError("Invalid window selection")
    if not day and (count is not None or start_window != 1):
        raise ValueError("Choose a day for a window slice")
    if dataset == "desktop":
        from .trajectory import desktop_days

        has_review, records = desktop_days(subject, day, workflow_reference)
    elif dataset == OSWORLD:
        if workflow_reference or profile not in (
            "foreground",
            "foreground+latest",
            "foreground+screen",
        ):
            raise ValueError(
                "Unsupported OSWorld-Persona profile or workflow reference"
            )
        profile = dataset + profile.removeprefix("foreground")
        has_review = False
        records = osworld.days(subject, day)
    elif dataset in BENCHMARKS:
        if profile != "foreground" or workflow_reference:
            raise ValueError(
                f"{dataset} does not support desktop media or workflow references"
            )
        profile = dataset
        has_review = False
        records = benchmark_days(subject, dataset, day)
    elif dataset == "teamily":
        from .teamily import teamily_days

        if profile != "foreground" or workflow_reference:
            raise ValueError(
                "Teamily does not support desktop media or workflow references"
            )
        profile = "teamily"
        has_review = False
        snapshot, records = teamily_days(subject, day)
    else:
        raise ValueError(f"Unknown dataset {dataset}")
    case = {
        "persona": subject.name,
        "profile": profile,
        "days": {},
        "windows": [],
        "reviewed_reference_available": has_review,
        "task_judge": task_judge,
    }
    events = []
    number = 0
    for name, windows, points, cards, reviewed_day, published in records:
        start = start_window - 1
        size = (
            count
            if count is not None
            else ceil((len(points) - start) * Decimal(str(fraction)))
        )
        points = points[start : start + size]
        if not points or len(points) != size:
            raise ValueError(f"Invalid window range in {subject.name}/{name}")
        keys = set()
        for event in points:
            key = event["id"].rsplit("/", 1)[1]
            keys.add(key)
            if dataset == "teamily" and not events:
                event["payload"]["activity"]["snapshot"] = snapshot
            events.append(event)
            case["windows"].append(
                {
                    "event": {
                        "id": event["id"],
                        "day": name,
                        "payload": {
                            k: event["payload"][k] for k in ("start_ns", "end_ns")
                        },
                    },
                    "observation": (windows[key].get("llm") or {}).get("observation")
                    or event["payload"]["activity"].copy(),
                }
            )
        catalog = []
        for card in cards:
            anchors = [k for k in card["anchors"] if k in keys]
            if anchors:
                if not card["candidates"]:
                    raise ValueError(f"No candidates for {anchors}")
                number += 1
                card_id = number if dataset == "teamily" else len(catalog) + 1
                catalog.append({**card, "anchors": anchors, "card": card_id})
        case["days"][name] = {
            **period_references(points, reviewed_day, published),
            "cards": catalog,
        }
    if not events:
        raise ValueError(f"No matching windows for {subject.name}")
    if dataset == OSWORLD:
        events[0]["payload"]["activity"]["history"] = osworld.history(subject)
    if dataset == "knowu":
        from .knowu import history

        events[0]["payload"]["activity"]["history"] = history(
            subject.with_suffix(".json")
        )
    if dataset == "teamily":
        case["supported_person"] = snapshot["supported_person"]["id"]
    return case, events
