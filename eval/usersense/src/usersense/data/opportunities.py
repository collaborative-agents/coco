"""Assemble the private catalog from reviewed or simulated day labels."""

import json


def rows(path):
    with path.open() as stream:
        for line in stream:
            yield json.loads(line)


def reviewed_cards(windows, annotations):
    """Use the participant's approved tasks and explicit same-offer links."""
    reviews = annotations["windows"]
    expected = {k for k, w in windows.items() if w["final_need_support"] == "yes"}
    if set(reviews) != expected or any(
        w["session_id"] != annotations["session"] for w in windows.values()
    ):
        raise ValueError("Review does not cover this recording")
    groups = {}
    for key in windows:
        if key not in reviews:
            continue
        review = reviews[key]
        if not review["done"] or review["worth_raising"] not in {"yes", "no"}:
            raise ValueError(f"Missing review at {key}")
        if review["worth_raising"] == "no":
            continue
        root = review.get("same_raising_as") or key
        if root != key and root not in groups:
            raise ValueError(f"Invalid review link at {key}")
        groups.setdefault(root, []).append(key)

    cards = []
    for root, anchors in groups.items():
        first = windows[root]
        tasks = []
        for key in anchors:
            review = reviews[key]
            approved = [t for t in review["tasks"] if t not in review["tasks_no"]]
            if review.get("tasks_own"):
                approved.append(review["tasks_own"])
            if not approved:
                raise ValueError(f"No approved goal at {key}")
            tasks.extend(approved)
        cards.append(
            {
                "card": len(cards) + 1,
                "anchors": anchors,
                "workflow": first["workflow_id"],
                "issue": first["issue"],
                "urgency": reviews[root]["urgency_choice"],
                "candidates": list(dict.fromkeys(tasks)),
                "recurrence": first["again_because"],
                "source": "human_annotations.json",
            }
        )
    return cards


def load_windows(path):
    windows = {}
    for window in rows(path):
        key = window["window_id"]
        start, end = window["start_ns"], window["end_ns"]
        if type(start) is not int or type(end) is not int or not 0 <= start <= end:
            raise ValueError(f"Invalid support window times for {key}")
        if not isinstance(key, str) or not key or key in windows:
            raise ValueError(f"Missing or duplicate support window ID: {key!r}")
        tasks = window.get("candidate_tasks", [])
        if not isinstance(tasks, list) or not all(
            isinstance(t, str) and t.strip() for t in tasks
        ):
            raise ValueError(f"Invalid candidate_tasks for window {key}")
        windows[key] = window
    return windows


def build_cards(labels):
    windows = load_windows(labels / "need_support_steps.jsonl")
    review = labels / "human_annotations.json"
    if review.exists():
        return windows, reviewed_cards(windows, json.loads(review.read_text()))
    if not (labels / "opportunities.jsonl").exists():
        # Small exported snippets can contain only window annotations.
        cards = [
            {
                "anchors": [key],
                "issue": w.get("issue"),
                "recurrence": w.get("again_because"),
                "candidates": w["candidate_tasks"],
                "workflow": w.get("workflow_id"),
                "urgency": w.get("urgency"),
            }
            for key, w in windows.items()
            if w.get("final_need_support") == "yes"
        ]
        return windows, [dict(c, card=i) for i, c in enumerate(cards, 1)]
    cards = []
    covered = []
    for i, op in enumerate(rows(labels / "opportunities.jsonl"), 1):
        group = [windows[k] for k in op["windows"]]
        covered.extend(op["windows"])
        # The aggregate label sometimes omits alternatives in later windows.
        tasks = list(op["candidate_tasks"])
        for w in group:
            tasks.extend(w["candidate_tasks"])
        cards.append(
            {
                "card": i,
                "anchors": op["windows"],
                "workflow": op["workflow_id"],
                "issue": op["issue"],
                "urgency": op["urgency"],
                "candidates": list(dict.fromkeys(tasks)),
                "rationale": op["rationale"],
                "recurrence": group[0]["again_because"],
                "evidence": {w["window_id"]: w["evidence"] for w in group},
            }
        )
    if sorted(covered) != sorted(
        k for k, w in windows.items() if w["final_need_support"] == "yes"
    ):
        raise ValueError("Opportunity anchors do not partition positive windows")
    return windows, cards
