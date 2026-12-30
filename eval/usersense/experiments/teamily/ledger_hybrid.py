"""Prioritize unresolved work before drafting a Manager A offer."""

import sys
import os
from pathlib import Path

from manager_ledger import initialize, track
from manager_policy import BUDGET, call
from manager_refined import Refined, refine, observer

HYBRIDS = ("selective", "review")


def signals(current, previous, delta, mode):
    suggestions = refine(current, previous, "scoped")
    # Ledger updates let the assistant reconsider work without a manager message.
    relevant = []
    for u in delta.updates:
        if u.state == "resolved":
            continue
        if (
            u.kind == "conflict"
            or (u.kind == "question" and ("Manager A" in u.issue or u.id))
            or (u.kind == "assignment" and u.id and u.state == "open")
        ):
            relevant.append(u)
        elif mode == "review" and u.kind == "question":
            relevant.append(u)
    return suggestions, relevant


class Hybrid(Refined):
    def __init__(self, directory, model, *, total_queries):
        super().__init__(directory, model, call, total_queries=total_queries)
        initialize(self.db)

    def actions(self, current):
        suggestions, items = signals(current, self.previous, self.delta, self.mode)
        for u in items:
            ch = self.sources[u.source - 1]["channel"]
            suggestions.append(
                [
                    ch,
                    "Check the outstanding "
                    + u.kind
                    + " against the actual chat: "
                    + u.issue
                    + " / "
                    + u.evidence,
                ]
            )
        return suggestions

    def context(self, seq, app=None):
        self.delta, self.sources, _ = track(self, seq)
        ctx = super().context(seq, app)
        if ctx is not None:
            ctx["register_changes"] = [u.model_dump() for u in self.delta.updates]
            ctx["open_register"] = [
                dict(row)
                for row in self.db.execute(
                    "SELECT id,channel,kind,owner,issue,evidence FROM items WHERE state!='resolved' ORDER BY seq DESC,id LIMIT 32"
                )
            ]
        return ctx

    def instruction(self):
        return (
            super().instruction()
            + """
The register is an imperfect summary. Verify it against the conversation. Resolutions
and cancellations supersede earlier requests. An ordinary new assignment or lack
of immediate response is insufficient. Do not repeat a prior offer. Do not offer
for another person's routine question, normal work in progress or hypothetical risk.
Choose the highest-value unmet need, prioritizing a concrete unanswered Manager A
question or conflicting instructions over generic follow-up. For financial or analytical
questions propose computing the actual requested figure, comparison or ranking,
including scope and sources. For rollout conflicts reconcile the two instructions,
name the exact unresolved choice, owner and next decision. For a missed deadline
cite original assignee, requested change, verification and timing. If an investigation
followed an incorrect premise, identify the corrected subject, remaining uncertainty
and human verifier. Task must be a concise OFFER of 50-95 English words under 900
characters. Preserve essential specifics. Do not write the full deliverable.
"""
            + (
                """Only act on register-only signals for a material unresolved conflict, a missed
commitment with concrete evidence, or a direct unanswered managerial decision.
Reject rhetorical questions, informal requests for status and isolated complaints."""
                if self.mode == "selective"
                else """Consider context-supported gaps even when the manager is not the latest speaker.
Check if an earlier request is still blocked or has a concrete action for its owner."""
            )
        )


if __name__ == "__main__":
    os.umask(0o077)
    Hybrid.mode = sys.argv.pop(1)
    if Hybrid.mode not in HYBRIDS:
        raise ValueError("Invalid mode")
    Hybrid.cache = Path(sys.argv.pop(1))
    Hybrid.cache.mkdir(parents=True, exist_ok=True)
    observer.CALL_OPTIONS["max_tokens"] = BUDGET
    observer.FREEHAND_POLICIES["baseline"] = Hybrid
    observer.main()
