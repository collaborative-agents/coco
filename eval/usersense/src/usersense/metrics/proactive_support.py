"""Score offers, suggested tasks and urgency on held-out activity windows."""

import re
from unicodedata import normalize


def normalized(text):
    return re.findall(r"[^\W_]+", normalize("NFKC", text).casefold())


def score_proactive_support(prediction, reference, training, judge=None):
    outcome = None
    any_match = None
    urgency_correct = None
    if reference is not None and not training:
        offered = bool(prediction["support"])
        wanted = reference["worth_raising"]
        outcome = ("tp" if offered else "fn") if wanted else ("fp" if offered else "tn")
        if wanted and reference.get("urgency") in ("now", "can_wait"):
            urgency_correct = (
                offered and prediction["support"][0]["urgency"] == reference["urgency"]
            )
        texts = [
            text for text in reference.get("candidate_tasks", []) if normalized(text)
        ]
        candidates = {tuple(normalized(text)) for text in texts}
        if wanted and candidates:
            tasks = [task for offer in prediction["support"] for task in offer["tasks"]]
            any_match = any(tuple(normalized(task)) in candidates for task in tasks)
            if judge and tasks and not any_match:
                any_match = any(judge(tasks, texts))
    return {
        "trigger_id": prediction["trigger_id"],
        "prediction": prediction,
        "support_reference": reference,
        "support_split": "training" if training else "evaluation",
        "offer_outcome": outcome,
        "support_decision_correct": outcome in ("tp", "tn")
        if outcome is not None
        else None,
        "any_candidate_match": any_match,
        "urgency_correct": urgency_correct,
    }


def proactive_support_metrics(windows):
    counts = dict.fromkeys(("tp", "fp", "fn", "tn"), 0)
    eligible = any_hit = 0
    urgency_windows = urgency_offers = urgency_hits = 0
    for window in windows:
        if window["offer_outcome"] is not None:
            counts[window["offer_outcome"]] += 1
        if window["any_candidate_match"] is not None:
            eligible += 1
            any_hit += window["any_candidate_match"]
        if window["urgency_correct"] is not None:
            urgency_windows += 1
            urgency_offers += window["offer_outcome"] == "tp"
            urgency_hits += window["urgency_correct"]
    denominator = 2 * counts["tp"] + counts["fp"] + counts["fn"]
    return {
        **counts,
        "offer_f1": 2 * counts["tp"] / denominator if denominator else None,
        "candidate_windows": eligible,
        "any_candidate_hits": any_hit,
        "any_candidate_match_rate": any_hit / eligible if eligible else None,
        "urgency_windows": urgency_windows,
        "urgency_offers": urgency_offers,
        "urgency_hits": urgency_hits,
        "urgency_accuracy": urgency_hits / urgency_windows if urgency_windows else None,
        "urgency_accuracy_when_offered": urgency_hits / urgency_offers
        if urgency_offers
        else None,
    }
