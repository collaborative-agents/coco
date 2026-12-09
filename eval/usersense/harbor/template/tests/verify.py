"""Grade the replay service's committed predictions against private references."""

import json
from pathlib import Path

from usersense.metrics.proactive_support import (
    proactive_support_metrics,
    score_proactive_support,
)
from usersense.metrics.workflow import daily_workflow_identity, workflow_identity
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
        "offer_f1",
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
        "profile": "foreground",
        "days": list(daily),
        **({"split": case["split"]} if "split" in case else {}),
        "windows": windows,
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
            rewards, report = grade(case, list(map(json.loads, stream)))
    except (FileNotFoundError, ValueError, AdapterError) as exc:
        rewards, report = {"completed": 0}, {"error": str(exc)}
    output.mkdir(parents=True, exist_ok=True)
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    (output / "reward.json").write_text(json.dumps(rewards) + "\n")


if __name__ == "__main__":
    verify(
        Path("/tests/case.json"),
        Path("/trial/predictions.jsonl"),
        Path("/logs/verifier"),
    )
