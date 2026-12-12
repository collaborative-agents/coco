"""Score offers, suggested tasks and urgency on held-out activity windows."""

import re
from itertools import groupby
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
        if "output_failure" in prediction:
            outcome = "fn" if wanted else "fp"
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


EPISODE_TOLERANCE = 2


def _episode_scope(window):
    # Replay IDs are persona/day/window. Unscored rows interrupt an episode.
    if window["offer_outcome"] is not None:
        return window["trigger_id"].rpartition("/")[0]


def _episode_counts(rows):
    episode_at = {}
    covered = set()
    common_tasks = set()
    episode_count = 0
    nearby_offers = []
    for i, window in enumerate(rows):
        outcome = window["offer_outcome"]
        if outcome in ("tp", "fn"):
            tasks = {
                tuple(normalized(task))
                for task in window["support_reference"].get("candidate_tasks", [])
                if normalized(task)
            }
            shared = common_tasks & tasks
            if i - 1 in episode_at and shared:
                common_tasks = shared
            else:
                episode_count += 1
                common_tasks = tasks
            episode_at[i] = episode_count
            if outcome == "tp":
                covered.add(episode_count)
        elif outcome == "fp" and window["prediction"]["support"]:
            nearby_offers.append(i)

    # Reserve all direct hits first. For each remaining offer, inspect the first
    # episode on either side; a different positive episode blocks further credit.
    for i in nearby_offers:
        candidates = []
        for direction in (-1, 1):
            for distance in range(1, EPISODE_TOLERANCE + 1):
                episode = episode_at.get(i + direction * distance)
                if episode is not None:
                    if episode not in covered:
                        candidates.append((distance, episode))
                    break
        if candidates:
            covered.add(min(candidates)[1])
    return episode_count, len(covered)


def proactive_support_metrics(windows):
    windows = list(windows)
    episodes = hits = 0
    for scope, rows in groupby(windows, key=_episode_scope):
        if scope is not None:
            total, covered = _episode_counts(rows)
            episodes += total
            hits += covered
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
    # A failed output on a negative retains its false-positive penalty but
    # cannot match an episode. Duplicates also stay in the precision denominator.
    charged_offers = counts["tp"] + counts["fp"]
    return {
        **counts,
        "episode_tolerance_windows": EPISODE_TOLERANCE,
        "episode_count": episodes,
        "episode_hits": hits,
        "episode_fp": charged_offers - hits,
        "episode_fn": episodes - hits,
        "episode_precision": hits / charged_offers if charged_offers else None,
        "episode_recall": hits / episodes if episodes else None,
        "episode_f1": 2 * hits / (charged_offers + episodes)
        if charged_offers + episodes
        else None,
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
