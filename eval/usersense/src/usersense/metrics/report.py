"""Verify the private judgment ledger without making a second model call."""

from usersense.metrics.proactive_support import decision, proactive_support_metrics
from usersense.metrics.task_match import Match
from usersense.metrics.workflow import (
    daily_workflow_identity,
    period_references,
    workflow_identity,
)
from usersense.models.replies import Prediction, validate_reply


def grade(case, rows):
    planned = len(case["windows"])
    if not rows or len(rows) > planned:
        raise ValueError(f"Expected {planned} decisions, received {len(rows)}")
    raised = {day: set() for day in case["days"]}
    known = set()
    predictions = []
    events = []
    for point, row in zip(case["windows"][: len(rows)], rows, strict=True):
        event = point["event"]
        day = event["day"]
        pred = validate_reply(event["id"], row["prediction"], Prediction)
        pred.register_workflow(known)
        match = None
        if pred.support:
            match = Match.model_validate(row["match"]).check(case["days"][day]["cards"])
        raw = pred.model_dump(exclude_unset=True)
        expected = decision(raw, match, raised[day])
        if expected != {k: v for k, v in row.items() if k != "judge_usage"}:
            raise ValueError(f"Inconsistent ledger at {event['id']}")
        predictions.append(raw)
        events.append(event)

    support = proactive_support_metrics(case, rows)
    daily = {}
    reviewed = {}
    for day, refs in case["days"].items():
        points = [e for e in events if e["day"] == day]
        if points:
            spans = period_references(points, refs["reviewed"], refs["published"])
            daily[day] = daily_workflow_identity(events, predictions, day, **spans)
            reviewed[day] = spans["reviewed"]
    workflow = workflow_identity(events, predictions, reviewed)
    workflow["reference_available"] = case["reviewed_reference_available"]
    complete = support["reward"] is not None
    rewards = {"completed": int(complete)}
    if complete:
        for key in ("reward", "reward_per_hour", "coverage", "acceptance_rate"):
            if support[key] is not None:
                rewards[key] = support[key]
        if workflow["reward"] is not None:
            rewards["workflow_identity"] = workflow["reward"]
        for day, result in daily.items():
            if result["reward"] is not None:
                rewards[f"workflow_identity_{day}"] = result["reward"]
    report = {
        "persona": case["persona"],
        "profile": case["profile"],
        "days": list(daily),
        "completed": complete,
        "windows": rows,
        "planned_windows": planned,
        "proactive_support": support,
        "task_judge_model": (case.get("task_judge") or {}).get("model"),
        "workflow_identity": workflow,
        "workflow_identity_by_day": daily,
    }
    return rewards, report
