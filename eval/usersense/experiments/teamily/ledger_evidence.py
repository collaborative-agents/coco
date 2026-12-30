"""Require direct management relevance or evidence of an execution failure."""

import os
from pathlib import Path
import re
import sys

from ledger_hybrid import Hybrid
from manager_refined import Refined, refine, observer
from manager_policy import BUDGET

MODES = ("direct", "escalation")


def urgent(u, text, mode):
    if u.state == "resolved":
        return False
    case = u.issue + " " + u.evidence
    if u.kind == "conflict":
        return bool(
            re.search(
                "instruct|policy|direction|decision|agree|conflicting|contradict|rule|分歧|冲突",
                case,
                re.I,
            )
        )
    if u.kind == "assignment":
        return bool(
            re.search(
                "overdue|missed deadline|not yet|past due|repeated request|still (?:not|running|using)|逾期|没完成|仍然|还是没",
                case,
                re.I,
            )
        )
    if not text:
        return False
    if re.search(
        "损失|费用|成本|支出|开销|优先|数据|排名|比例|指标|percent|budget|cost|impact|loss|priority",
        text,
        re.I,
    ):
        return True
    return mode == "escalation" and bool(
        re.search(
            "为什么|为啥|如何|怎么|什么原因|找不到|失败|没法|无法|对么|对吗|why|cannot|can't|which|how",
            text,
            re.I,
        )
    )


class Evidence(Hybrid):
    def actions(self, current):
        actions = refine(current, self.previous, "scoped")
        for u in self.delta.updates:
            ch = self.sources[u.source - 1]["channel"]
            own = " ".join(
                m["text"]
                for m in self.sources
                if m["channel"] == ch and m["author"] == current["supported_person"]
            )
            if not urgent(u, own, self.mode):
                continue
            if u.kind == "question" and not re.search(
                "[？?]|多少|如何|排名|损失|什么|怎么|么|吗|是否|为啥|why|what|which|how",
                own,
                re.I,
            ):
                continue
            # No speculative management questions about a peer's unrelated thread.
            if (
                u.kind == "question"
                and self.sources[u.source - 1]["author"] != current["supported_person"]
                and not u.id
            ):
                continue
            actions.append(
                [
                    ch,
                    "Verify this open "
                    + u.kind
                    + " using the live exchange: "
                    + u.issue
                    + " / "
                    + u.evidence,
                ]
            )
        return actions

    def instruction(self):
        return (
            Refined.instruction(self)
            + """
Treat register entries as tentative. Check current and earlier replies for a real
resolution. Prefer a specific scoped artifact from the channel hints if applicable.
Otherwise require ONE of the following. A direct, consequential, unanswered management
question needs an actual analysis, not a reminder. Specify figures, dates, sources
and assumptions. For priority questions propose ranking the named alternatives by
measured impact and identifying the biggest remaining driver. For a corrected
investigation restore the initial scope, separate verified results from uncertainty,
and involve the correct human expert. For an assignment slipping past a deadline,
cite requested change, original requester, owner, expected timing, present discrepancy
and a check for completion. For incompatible instructions, reconcile who requested
what, detail concrete alternatives and conditions, identify exactly which decision
is pending and prepare a decision request for the responsible parties. Reject routine
status, passive alerts, hypothetical risks and ordinary assignments in progress.
Stay silent on unrelated items and previous offers. No duplicate reminders.
One concise English task of 50-95 words under 900 characters. Do not generate the deliverable."""
        )


if __name__ == "__main__":
    os.umask(0o077)
    Evidence.mode = sys.argv.pop(1)
    if Evidence.mode not in MODES:
        raise ValueError("Invalid mode")
    Evidence.cache = Path(sys.argv.pop(1))
    Evidence.cache.mkdir(parents=True, exist_ok=True)
    observer.CALL_OPTIONS["max_tokens"] = BUDGET
    observer.FREEHAND_POLICIES["baseline"] = Evidence
    observer.main()
