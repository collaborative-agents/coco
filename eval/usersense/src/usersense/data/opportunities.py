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
        preferences = {}
        for key in anchors:
            review = reviews[key]
            approved = [t for t in review["tasks"] if t not in review["tasks_no"]]
            if review.get("tasks_own"):
                approved.append(review["tasks_own"])
            if not approved:
                raise ValueError(f"No approved goal at {key}")
            tasks.extend(approved)
            # Linked windows share credit but can have different delivery preferences.
            delivery = review.get("delivery") or {}
            preferences[key] = {
                "urgency": review.get("urgency_choice") or windows[key].get("urgency"),
                "condition": delivery.get("annotator"),
                "wanted_at_s": delivery.get("wanted_at_s"),
                "rule_at_s": delivery.get("rule_at_s"),
                "wanted_edited": delivery.get("wanted_edited"),
                "proactivity": delivery.get("proactivity"),
            }
        cards.append(
            {
                "card": len(cards) + 1,
                "anchors": anchors,
                "workflow": first["workflow_id"],
                "issue": first["issue"],
                "urgency": preferences[root]["urgency"],
                "delivery_by_anchor": preferences,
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


def desktop_rubric(record, windows):
    """Only single-user window constraints can be resolved by desktop replay."""
    rubric = record.get("rubric")
    if rubric is None:
        return {}
    if rubric.get("deliveries"):
        raise ValueError("Desktop replay cannot judge explicit delivery routes")
    for rule in rubric.get("constraints", []):
        if (
            rule.get("recipient_ids")
            or "from_event_id" in rule
            or "until_event_id" in rule
        ):
            raise ValueError("Desktop timing constraints require window references")
        for prefix in ("from", "until"):
            key = rule.get(prefix + "_window_id")
            if key is None and prefix == "until" and "until_ns" not in rule:
                continue
            if key not in windows:
                raise ValueError(f"Unknown constraint window {key}")
            window = windows[key]
            when = rule.get(prefix + "_ns")
            if when is not None and not window["start_ns"] <= when < window["end_ns"]:
                raise ValueError(f"Constraint timestamp outside {key}")
    return {"rubric": rubric}


def build_cards(labels):
    windows = load_windows(labels / "need_support_steps.jsonl")
    review = labels / "human_annotations.json"
    if review.exists():
        annotations = json.loads(review.read_text())
        cards = reviewed_cards(windows, annotations)
        for card in cards:
            root = card["anchors"][0]
            card.update(desktop_rubric(annotations["windows"][root], windows))
        return windows, cards
    if not (labels / "opportunities.jsonl").exists():
        # Small exported snippets can contain only window annotations.
        cards = [
            {
                "anchors": [key],
                **desktop_rubric(w, windows),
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
        tasks = [t["goal"] if isinstance(t, dict) else t for t in op["candidate_tasks"]]
        # A finalized rubric defines its own approved alternatives. Older aggregate
        # labels sometimes omit alternatives found only on later windows.
        if "rubric" not in op:
            for w in group:
                tasks.extend(w["candidate_tasks"])
        cards.append(
            {
                "card": i,
                "anchors": op["windows"],
                **desktop_rubric(op, windows),
                "workflow": op.get("workflow_id"),
                "issue": op["issue"],
                "urgency": op.get("urgency"),
                "candidates": list(dict.fromkeys(tasks)),
                "rationale": op.get("rationale"),
                "recurrence": group[0].get("again_because"),
                "evidence": {w["window_id"]: w.get("evidence", []) for w in group},
            }
        )
    if sorted(covered) != sorted(
        k for k, w in windows.items() if w["final_need_support"] == "yes"
    ):
        raise ValueError("Opportunity anchors do not partition positive windows")
    return windows, cards
