"""Verify the private judgment ledger without making a second model call."""

from usersense.metrics.proactive_support import (
    SupportEvaluator,
    proactive_support_metrics,
)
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
    evaluator = SupportEvaluator(case)
    known = set()
    predictions = []
    events = []
    for point, row in zip(case["windows"][: len(rows)], rows, strict=True):
        event = point["event"]
        pred = validate_reply(event["id"], row["prediction"], Prediction)
        pred.register_workflow(known)
        raw = pred.model_dump(exclude_unset=True)
        try:
            expected = evaluator.evaluate(raw, recorded=row)
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError(f"Inconsistent ledger at {event['id']}: {exc}") from exc
        if expected != row:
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
    if case["profile"] == "teamily":
        report["supported_person"] = case["supported_person"]
        report["opportunities"] = [
            {
                key: card[key]
                for key in ("card", "opportunity_id", "shared_opportunity_id", "source")
            }
            for data in case["days"].values()
            for card in data["cards"]
        ]
    return rewards, report
