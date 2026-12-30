"""Offline tests for Ops B routing and independent offer review."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))

import ops_b_general as policy


def activity(author=None, text="hello", **fields):
    events = []
    if author:
        events.append(
            {
                "payload": {
                    "author_kind": "human",
                    "author": author,
                    "text": text,
                    "channel_id": "vendor",
                    **fields,
                }
            }
        )
    return {"supported_person": "Ops B", "events": events}


class Routing(unittest.TestCase):
    def test_new_topic_or_escalation(self):
        for msg in (
            activity("Ops B"),
            activity("Lead", mentions=["Ops B"]),
            activity("Lead", quoted={"author": "Ops B"}),
        ):
            self.assertEqual(policy.actions_for(msg, activity()), [["vendor", policy.GENERAL]])

    def test_delayed_reply(self):
        self.assertEqual(
            policy.actions_for(activity("Lead"), activity("Ops B")),
            [["vendor", policy.FOLLOWUP]],
        )

    def test_specific_hint(self):
        hints = policy.actions_for(activity("Ops B", "How many credits?"), activity())
        self.assertEqual(len(hints), 1)
        self.assertIn("numeric allowance", hints[0][1])

    def test_ignore_passive(self):
        self.assertFalse(policy.actions_for(activity("Lead"), activity()))
        self.assertFalse(policy.actions_for(activity("Bot", "Ops B", author_kind="bot"), activity("Ops B")))

    def test_wrong_person(self):
        with self.assertRaises(ValueError):
            policy.actions_for({**activity(), "supported_person": "QA D"}, activity())


class Reviewer(unittest.TestCase):
    proposal = json.dumps(
        {
            "action": "offer",
            "summary": "Check terms",
            "tasks": ["Verify entitlement"],
            "workflow": None,
            "urgency": "now",
        }
    )

    def predict(self):
        context = {
            "current": activity("Ops B", "How many credits?"),
            "prior_chat": [],
            "prior_offers": [],
            "possible_actions": [["vendor", "suggestion"]],
        }
        raw, usage = policy.checked_call("model", "prompt", context, [], ["history"])
        return policy.observer.DECISION.validate_json(raw), usage

    @patch.object(policy, "call")
    def test_approved_revision(self, mock):
        mock.side_effect = [
            (self.proposal, {"total_tokens": 10}),
            ('{"approve":true,"task":"Check credits against the plan."}', {"total_tokens": 6}),
        ]
        result, usage = self.predict()
        self.assertEqual(result.tasks, ["Check credits against the plan."])
        self.assertEqual(usage["total_tokens"], 16)
        args = mock.call_args.args
        self.assertNotIn("possible_actions", args[2])
        self.assertIn("current", args[2])
        self.assertIn("prior_offers", args[2])
        self.assertEqual(args[-1], [])

    @patch.object(policy, "call")
    def test_rejection_or_invalid_review(self, mock):
        for verdict in ('{"approve":false}', "invalid", '{"approve":"true","task":"x"}'):
            mock.side_effect = [(self.proposal, {}), (verdict, {})]
            self.assertEqual(self.predict()[0].action, "silent")

    @patch.object(policy, "call")
    def test_silence_uses_single_call(self, mock):
        mock.return_value = ('{"action":"silent","summary":"FYI","workflow":null}', {})
        self.assertEqual(self.predict()[0].action, "silent")
        mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
