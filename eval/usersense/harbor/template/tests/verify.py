"""Grade the replay service's committed predictions against private references."""

import json
from pathlib import Path

from usersense.metrics.proactive_support import (
    proactive_support_metrics,
    score_proactive_support,
)
from usersense.metrics.task_match import judge_window_matches
from usersense.metrics.workflow import (
    daily_workflow_identity,
    period_references,
    workflow_identity,
)
from usersense.models.replies import AdapterError, Prediction, validate_reply


def grade(case, predictions):
    points = case["windows"]
    if len(predictions) != len(points):
        raise ValueError(
            f"Expected {len(points)} predictions, received {len(predictions)}"
        )
    known = set()
    windows = []
    events = []
    for point, pred in zip(points, predictions, strict=True):
        event = point["event"]
        prediction = validate_reply(event["id"], pred, Prediction)
        prediction.register_workflow(known)
        events.append(event)
        windows.append(
            score_proactive_support(pred, point["reference"], point["training"])
        )
    failures = [
        {"trigger_id": pred["trigger_id"], **pred["output_failure"]}
        for pred in predictions
        if "output_failure" in pred
    ]
    support = proactive_support_metrics(windows)
    daily = {
        day: daily_workflow_identity(
            events, predictions, day, refs["reviewed"], refs["published"]
        )
        for day, refs in case["days"].items()
    }
    reviewed = {day: refs["reviewed"] for day, refs in case["days"].items()}
    workflow = workflow_identity(events, predictions, reviewed)
    workflow["reference_available"] = case["reviewed_reference_available"]
    rewards = {"completed": 1}
    for name in (
        "offer_precision",
        "offer_recall",
        "offer_f1",
        "strict_window_f1",
        "false_alarm_rate",
        "opportunity_precision",
        "opportunity_recall",
        "opportunity_f1",
        "episode_precision",
        "episode_recall",
        "episode_f1",
        "any_candidate_match_rate",
        "urgency_accuracy",
        "urgency_accuracy_when_offered",
    ):
        if support[name] is not None:
            rewards[name] = support[name]
    for day, result in daily.items():
        if result["reward"] is not None:
            rewards[f"workflow_identity_{day}"] = result["reward"]
    if workflow["reward"] is not None:
        rewards["workflow_identity"] = workflow["reward"]
    return rewards, {
        "persona": case["persona"],
        "profile": case.get("profile", "foreground"),
        "days": list(daily),
        **({"split": case["split"]} if "split" in case else {}),
        "windows": windows,
        **({"output_failures": failures} if failures else {}),
        "proactive_support": {
            **support,
            "training_day": case["training_day"],
            "task_judge_model": None,
            "feedback_examples": case["feedback_examples"],
            "task_match_method": "normalized_exact",
        },
        "workflow_identity": workflow,
        "workflow_identity_by_day": daily,
    }


def verify(case_path, transcript, output):
    case = json.loads(case_path.read_text())
    try:
        with transcript.open() as stream:
            predictions = list(map(json.loads, stream))
        total = len(case["windows"])
        if 0 < len(predictions) < total:
            points = case["windows"][: len(predictions)]
            days = {}
            for day, refs in case["days"].items():
                observed = [
                    (p["event"], p["reference"])
                    for p in points
                    if p["event"]["day"] == day
                ]
                if observed:
                    days[day] = period_references(observed, **refs)
            _, report = grade({**case, "windows": points, "days": days}, predictions)
            report["partial"] = {
                "completed_windows": len(points),
                "planned_windows": total,
                "completed_training_windows": sum(p["training"] for p in points),
                "completed_test_windows": sum(not p["training"] for p in points),
                "last_trigger_id": points[-1]["event"]["id"],
            }
            rewards = {"completed": 0}
        else:
            rewards, report = grade(case, predictions)
    except (FileNotFoundError, ValueError, AdapterError) as exc:
        rewards, report = {"completed": 0}, {"error": str(exc)}
    judge_path = case_path.with_name("task_judge.json")
    if judge_path.is_file() and "windows" in report:
        config = json.loads(judge_path.read_text())
        contexts = json.loads(case_path.with_name("judge_context.json").read_text())
        metrics = judge_window_matches(report["windows"], contexts, config)
        report["proactive_support"].update(metrics)
        rate = metrics["semantic_candidate_match_rate"]
        if rewards["completed"] and rate is not None:
            rewards["semantic_candidate_match_rate"] = rate
    output.mkdir(parents=True, exist_ok=True)
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    (output / "reward.json").write_text(json.dumps(rewards) + "\n")


if __name__ == "__main__":
    verify(
        Path("/tests/case.json"),
        Path("/trial/predictions.jsonl"),
        Path("/logs/verifier"),
    )
