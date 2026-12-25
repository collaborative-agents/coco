"""Apply one reward per decision and keep credit private to this rollout."""

from collections import Counter, deque

from usersense.metrics.judge import (
    Activity,
    Interaction,
    JudgeInput,
    Judgment,
    ProactiveSupportJudge,
    eligible_cards,
)


def credit_scope(case, day):
    return None if case["profile"] == "teamily" else day


def catalogs(case):
    """Desktop credit resets daily. Teamily cards span the selected episode."""
    if case["profile"] == "teamily":
        return {None: [card for day in case["days"].values() for card in day["cards"]]}
    return {name: day["cards"] for name, day in case["days"].items()}


class SupportEvaluator:
    """Build causal inputs and commit verified rewards once, in recording order."""

    def __init__(self, case):
        self.case = case
        self.judge = ProactiveSupportJudge(case.get("task_judge"))
        self.activity_history = deque(maxlen=9)
        self.interaction_history: list[Interaction] = []
        self.catalogs = catalogs(case)
        self.raised = {scope: set() for scope in self.catalogs}
        self.observed = {scope: {} for scope in self.catalogs}
        self.index = 0

    def evaluate(self, prediction, *, recorded=None):
        """When verifying a recorded row, never request another model judgment."""
        point = self.case["windows"][self.index]
        event = point["event"]
        tid = event["id"]
        if prediction["trigger_id"] != tid:
            raise ValueError("Prediction out of order")
        day = event["day"]
        scope = credit_scope(self.case, day)
        current = Activity(
            day=day,
            trigger_id=tid,
            end_ns=event["payload"]["end_ns"],
            observation=point["observation"],
            agent_summary=prediction.get("summary"),
        )
        row = {"trigger_id": tid, "prediction": prediction, "feedback": None}
        key = tid.rsplit("/", 1)[-1]
        if "output_failure" in prediction:
            row.update(reward=None, outcome="failure")
        elif not prediction["support"]:
            row.update(reward=0, outcome="silent")
        else:
            observed = {**self.observed[scope], key: tid}
            cards = list(
                eligible_cards(self.catalogs[scope], observed, key, current.end_ns)
            )
            credited = self.raised[scope]
            if self.case["profile"] == "teamily":
                # After a hard deadline a late offer scores -1, even after credit.
                credited = credited.intersection(card.card for card in cards)
            request = JudgeInput(
                supported_person=self.case.get("supported_person"),
                offer=prediction["support"][0]["tasks"],
                activity=[*self.activity_history, current],
                interaction_history=self.interaction_history,
                cards=cards,
                credited_cards=sorted(credited),
            )
            if recorded is None:
                verdict, usage = self.judge.evaluate(request)
            else:
                verdict = Judgment.model_validate(
                    {**recorded["match"], "reward": recorded["reward"]}
                ).check(request)
                usage = recorded.get("judge_usage")
            row.update(
                match=verdict.model_dump(exclude={"reward"}),
                reward=verdict.reward,
                outcome=verdict.outcome,
                feedback="Accept" if verdict.reward == 1 else "Reject",
            )
            if usage is not None:
                row["judge_usage"] = usage
            self.interaction_history.append(
                Interaction(
                    day=day,
                    trigger_id=tid,
                    end_ns=current.end_ns,
                    offer=request.offer,
                    matched_card=verdict.card,
                    matched_candidate=verdict.candidate,
                    outcome=verdict.outcome,
                    reward=verdict.reward,
                    feedback=row["feedback"],
                    reason=verdict.reason,
                )
            )
            if verdict.reward == 1:
                self.raised[scope].add(verdict.card)
        self.observed[scope][key] = tid
        self.activity_history.append(current)
        self.index += 1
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
        scope = credit_scope(case, day)
        ends[scope, event["id"].rsplit("/", 1)[-1]] = end
    hours = sum(end - start for start, end in bounds.values()) / 3.6e12
    groups = catalogs(case)
    offsets = []
    for row in rows:
        if row["feedback"] != "Accept":
            continue
        tid = row["trigger_id"]
        _, day, key = tid.rsplit("/", 2)
        card = row["match"]["card"]
        scope = credit_scope(case, day)
        anchors = groups[scope][card - 1]["anchors"]
        nearest = min(anchors, key=lambda a: abs(ends[scope, a] - ends[scope, key]))
        offsets.append(
            {
                "id": tid,
                "card": card,
                "anchor": nearest,
                "offset_seconds": round(
                    (ends[scope, key] - ends[scope, nearest]) / 1e9, 3
                ),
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
