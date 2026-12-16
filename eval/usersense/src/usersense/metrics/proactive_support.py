"""Apply one reward per decision and keep credit private to this rollout."""

from collections import Counter

from usersense.metrics.task_match import Match, judge


def score(match, raised):
    if match.card is None or match.exception in ("resolved", "declined"):
        return -1
    if match.exception == "deferred" or match.card in raised:
        return -0.5
    raised.add(match.card)
    return 1


def decision(prediction, match, raised):
    """Deterministic ledger entry, shared by live replay and verification."""
    row = {
        "trigger_id": prediction["trigger_id"],
        "prediction": prediction,
        "feedback": None,
    }
    if "output_failure" in prediction:
        return {**row, "reward": None, "outcome": "failure"}
    if not prediction["support"]:
        return {**row, "reward": 0, "outcome": "silent"}
    reward = score(match, raised)
    outcome = (
        "accepted"
        if reward > 0
        else match.exception or ("unmatched" if match.card is None else "repeat")
    )
    return {
        **row,
        "match": match.model_dump(),
        "reward": reward,
        "outcome": outcome,
        "feedback": "Accept" if reward > 0 else "Reject",
    }


class SupportEvaluator:
    def __init__(self, case):
        self.case = case
        self.history = []
        self.raised = {day: set() for day in case["days"]}

    def evaluate(self, prediction):
        point = self.case["windows"][len(self.history)]
        event = point["event"]
        if prediction["trigger_id"] != event["id"]:
            raise ValueError("Prediction out of order")
        day = event["day"]
        cards = self.case["days"][day]["cards"]
        current = [event["id"], prediction.get("summary") or point["observation"]]
        match = None
        usage = None
        if prediction["support"]:
            if cards:
                config = self.case.get("task_judge")
                if not config:
                    raise ValueError("Configure a task judge for online offers")
                match, usage = judge(
                    config,
                    cards,
                    {
                        "activity": [*self.history[-9:], current],
                        "goal": prediction["support"][0]["tasks"],
                        "observation": point["observation"],
                    },
                )
                match.check(cards)
            else:
                match = Match(
                    card=None,
                    candidate=None,
                    exception=None,
                    reason="No eligible cards",
                )
        row = decision(prediction, match, self.raised[day])
        if usage is not None:
            row["judge_usage"] = usage
        self.history.append(current)
        return row


def proactive_support_metrics(case, rows):
    counts = Counter(row["outcome"] for row in rows)
    total_cards = sum(len(d["cards"]) for d in case["days"].values())
    accepted = counts["accepted"]
    offers = sum(row["feedback"] is not None for row in rows)
    bounds = {}
    ends = {}
    for point in case["windows"]:
        event = point["event"]
        day = event["day"]
        start, end = (event["payload"][k] for k in ("start_ns", "end_ns"))
        left, right = bounds.get(day, (start, end))
        bounds[day] = (min(left, start), max(right, end))
        ends[day, event["id"].rsplit("/", 1)[-1]] = end
    hours = sum(end - start for start, end in bounds.values()) / 3.6e12
    offsets = []
    for row in rows:
        if row["feedback"] != "Accept":
            continue
        tid = row["trigger_id"]
        _, day, key = tid.rsplit("/", 2)
        card = row["match"]["card"]
        anchors = case["days"][day]["cards"][card - 1]["anchors"]
        nearest = min(anchors, key=lambda a: abs(ends[day, a] - ends[day, key]))
        offsets.append(
            {
                "id": tid,
                "card": card,
                "anchor": nearest,
                "offset_seconds": round((ends[day, key] - ends[day, nearest]) / 1e9, 3),
            }
        )
    complete = len(rows) == len(case["windows"]) and not counts["failure"]
    total = sum(row["reward"] for row in rows) if complete else None
    return {
        "original_hours": hours,
        "offers": offers,
        "counts": dict(counts),
        "reward": total,
        "reward_per_hour": total / hours if hours and complete else None,
        "opportunities": total_cards,
        "coverage": accepted / total_cards if total_cards and complete else None,
        "acceptance_rate": accepted / offers if offers else None,
        "accepted_offsets": offsets,
    }
