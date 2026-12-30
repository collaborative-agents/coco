"""Test grounding for QA C's semantic triage."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
from qa_c_selective import General, ME, Need, eligible


def need(role, gap="handoff"):
    return Need(source=1, role=role, gap=gap, change="Changed", artifact="Plan")


def msg(author, text="", mentions=(), kind="human"):
    return dict(
        author=author, text=text, mentions=mentions, author_kind=kind, channel_id="dev"
    )


class SelectiveQATests(unittest.TestCase):
    def test_same_channel_not_enough(self):
        other = msg("QA D", "I found a problem")
        for role in ("none", "self", "assigned"):
            self.assertFalse(eligible(need(role), other))
        self.assertTrue(eligible(need("product"), other))
        self.assertFalse(eligible(need("product"), msg("bot", kind="bot")))

    def test_new_domain(self):
        fresh = msg(ME, "The export is garbled")
        activity = dict(supported_person=ME, events=[dict(payload=fresh)])
        self.assertTrue(General.actions(None, activity))
        self.assertTrue(eligible(need("self", "other"), fresh))
        self.assertFalse(eligible(need("self", "skip"), fresh))

    def test_request_evidence(self):
        assignment = need("assigned", "specification")
        self.assertTrue(eligible(assignment, msg("A", "@QA C please write a plan")))
        self.assertTrue(eligible(assignment, msg("A", mentions=[ME])))
        self.assertFalse(eligible(assignment, msg(ME, mentions=[ME])))
        self.assertFalse(eligible(assignment, msg("A", mentions=["QA D"])))
