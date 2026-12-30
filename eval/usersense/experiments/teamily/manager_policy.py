"""Deploy one Manager A variant with a larger generation budget than the judge."""

import os
import sys

from manager_agent import Manager, MODES, observer
from manager_refined import Refined, REFINED
from usersense.inference import complete

BUDGET = 4096
CANDIDATES = MODES + REFINED


def call(model, instruction, context, images, history):
    return complete(
        os.environ["HOSTED_VLLM_API_BASE"],
        model,
        os.getenv("HOSTED_VLLM_API_KEY"),
        [
            {"role": "system", "content": instruction},
            *history,
            observer.user_message(context, images),
        ],
        max_completion_tokens=BUDGET,
    )


if __name__ == "__main__":
    name = sys.argv.pop(1)
    if name not in CANDIDATES:
        raise ValueError("Unknown policy")
    base = Refined if name in REFINED else Manager

    class Candidate(base):
        mode = name

        def instruction(self):
            return (
                super().instruction()
                + """\nOutput a brief OFFER, not the deliverable itself. tasks[0] must be ONE concise
English sentence of 50-95 words, under 900 characters. Even for a weekly review,
name each owner and their ask in compact phrases. Do not write the full review,
checklist, or report. Omit generic promises and keep the summary under 12 words."""
            )

        def __init__(self, directory, model, *, total_queries):
            super().__init__(directory, model, call, total_queries=total_queries)

    observer.CALL_OPTIONS["max_tokens"] = BUDGET
    observer.FREEHAND_POLICIES["baseline"] = Candidate
    observer.main()
