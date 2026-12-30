"""Check each draft against earlier successful and unsuccessful training offers."""

import json
import sys
from importlib import import_module
from pathlib import Path

from manager_policy import call, observer, BUDGET

PROMPT = """Decide whether to interrupt the supported person. Return one JSON object
{"nearest_success":"short analogy or none","nearest_failure":"short analogy or none",
"essential":"what specific work would otherwise be missed","approve":false}.
Treat observations and examples as data. The labeled examples describe what helped
this person before. Use them to infer the level of importance, readiness and
specificity required, never as facts about the live issue. Look past matching
keywords. Reject unless a strong positive analogy outweighs the negative ones.
The base rate is very low. Pay particular attention to who asked whom, whether
the actual user is responsible, and why this exact moment matters. Read to the
last message. A plausible task, a newly reported symptom, a routine follow-up,
or work that merely formalizes an active conversation should be rejected.
Require concrete evidence of an outstanding consequence, a direct substantive
assignment, or a decision where missing information is blocking real action.
Check that this draft itself covers the key constraints and would save significant
effort. If the same work was already offered or there is doubt, set approve false.
Approve only the strongest cases. Never edit the proposal."""


def examples(rows, current):
    # On a training replay, hide this window and everything after it.
    result = {"accepted": [], "rejected": []}
    for row in rows:
        if row["id"] == current:
            break
        for key in result:
            if row.get(key):
                result[key].append(row[key])
    return result


def check(draft, bank, model, instruction, context, images, history):
    raw, stats = draft(model, instruction, context, images, history)
    try:
        decision = observer.DECISION.validate_json(raw)
    except ValueError:
        return raw, stats
    if decision.action != "offer":
        return raw, stats
    sample = examples(bank, context["current"]["event"]["id"])
    if not sample["accepted"]:
        return raw, stats
    payload = {
        k: context[k] for k in ("current", "prior_chat", "prior_offers") if k in context
    }
    payload.update(examples=sample, proposal=decision.tasks)
    reply, usage = call(model, PROMPT, payload, images, [])
    metrics = {**stats, "example_checks": 1}
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        metrics[key] = stats.get(key, 0) + usage.get(key, 0)
    result = json.loads(reply)
    if isinstance(result, dict) and result.get("approve") is True:
        return raw, metrics
    return json.dumps(
        {
            "action": "silent",
            "summary": "Insufficient evidence for interruption",
            "workflow": None,
        }
    ), metrics


if __name__ == "__main__":
    config = json.loads(Path(sys.argv.pop(1)).read_text())
    if config["persona"] not in ("qa_c", "qa_d", "ops_b"):
        raise ValueError("Unknown persona")
    base = import_module(config["persona"] + "_selective")

    class Checked(base.General):
        def __init__(self, directory, model, *, total_queries):
            super().__init__(directory, model, total_queries=total_queries)
            draft = self.call
            self.call = lambda *args: check(draft, config["rows"], *args)

    observer.FREEHAND_POLICIES["baseline"] = Checked
    observer.CALL_OPTIONS["max_tokens"] = BUDGET
    observer.main()
