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
    # Only an actual offer on a scored positive window can cover a card.
    covered_cards = {
        card
        for w in windows
        if w["offer_outcome"] == "tp"
        for card in w["support_reference"].get("opportunity_ids", [])
    }
    annotated_cards = set()
    singleton_hits = singleton_count = 0
    strict_counts = counts.copy()
    wrong_yes = all_yes = 0
    eligible = any_hit = 0
    urgency_windows = urgency_offers = urgency_hits = 0
    for window in windows:
        outcome = window["offer_outcome"]
        adjusted = outcome
        if outcome is not None:
            strict_counts[outcome] += 1
            if outcome in ("tp", "fn"):
                memberships = window["support_reference"].get("opportunity_ids", [])
                if memberships:
                    annotated_cards.update(memberships)
                else:
                    singleton_count += 1
                    singleton_hits += outcome == "tp"
            if window["prediction"]["support"]:
                all_yes += 1
                wrong_yes += outcome == "fp"
            elif outcome == "fn" and "output_failure" not in window["prediction"]:
                if covered_cards.intersection(
                    window["support_reference"].get("opportunity_ids", [])
                ):
                    adjusted = "tp"
            counts[adjusted] += 1
        window["span_offer_outcome"] = adjusted
        window["support_decision_correct"] = (
            adjusted in ("tp", "tn") if adjusted else None
        )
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
    charged_offers = strict_counts["tp"] + strict_counts["fp"]
    strict_denominator = charged_offers + strict_counts["tp"] + strict_counts["fn"]
    card_count = len(annotated_cards) + singleton_count
    card_hits = len(covered_cards) + singleton_hits
    card_charged = card_hits + counts["fp"]
    positives = counts["tp"] + counts["fn"]
    predicted = counts["tp"] + counts["fp"]
    return {
        **counts,
        "offer_precision": counts["tp"] / predicted if predicted else None,
        "offer_recall": counts["tp"] / positives if positives else None,
        "strict_window_f1": 2 * strict_counts["tp"] / strict_denominator
        if strict_denominator
        else None,
        "opportunity_count": card_count,
        "opportunity_hits": card_hits,
        "opportunity_precision": card_hits / card_charged if card_charged else None,
        "opportunity_recall": card_hits / card_count if card_count else None,
        "opportunity_f1": 2 * card_hits / (card_count + card_charged)
        if card_count + card_charged
        else None,
        "wrong_yes": wrong_yes,
        "all_yes": all_yes,
        "false_alarm_rate": wrong_yes / all_yes if all_yes else None,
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
