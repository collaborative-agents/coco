"""Apply an extra interruption check to a persona's broader routing policy."""

from importlib import import_module
import sys

CHECK = """
Before offering, silently check the strongest reason to stay quiet. Imagine
the recipient rejecting an interruption because a teammate is already doing
the work. What specific missing output could the assistant still produce
that changes a decision or removes manual work right now? Require evidence
of responsibility AND a distinct, consequential gap. A message to the group,
a question someone can answer directly, or an interesting anomaly alone is
insufficient. Watch for a second signal such as a failed attempt, recurrence,
missed commitment, conflicting evidence or a newly quantified risk. A direct
assignment to produce a concrete artifact can suffice on its own. Reject a
proposal that merely repeats the assignment, asks for status, tracks ongoing
work or summarizes what everyone just read. If justified, offer the missing
artifact with its scope, original constraints and how to check the result.
Do this check internally and keep the original output format.
"""


if __name__ == "__main__":
    name = sys.argv.pop(1)
    if name not in ("qa_c", "ops_b", "qa_d"):
        raise ValueError("Unknown persona")
    module = import_module(name + "_general")

    class Reviewed(module.General):
        def instruction(self):
            return super().instruction() + CHECK

    module.observer.CALL_OPTIONS["max_tokens"] = module.BUDGET
    module.observer.FREEHAND_POLICIES["baseline"] = Reviewed
    module.observer.main()
