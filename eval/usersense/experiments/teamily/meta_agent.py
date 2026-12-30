"""Deploy a single adapted policy in SQLite-freehand."""

import json
import sys
from pathlib import Path
from agent import Learned, observer
from meta_policy import route


class Personal(Learned):
    def actions(self, current):
        if current["supported_person"] != self.policy["person"]:
            raise ValueError("Wrong persona for policy")
        if not route(self.policy["gate"], current):
            return []
        return [["all relevant channels", self.policy["guide"]]]

    def instruction(self):
        return (
            super().instruction()
            + """
The personal guide describes patterns from this person's past needs. Transfer
the underlying work to new topics. Only act on evidence in the live chat.
A useful deliverable may also be for the supported person's own outgoing
requests or commitments. Look for follow-up work left by partial answers.
An assignment alone does not close a need to reconcile or track multiple items.
Do not merely restate a message. Include the full proposed work in tasks[0]."""
        )


if __name__ == "__main__":
    Personal.policy = json.loads(Path(sys.argv.pop(1)).read_text())
    observer.FREEHAND_POLICIES["baseline"] = Personal
    observer.main()
