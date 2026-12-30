"""Offline checks of Ops B selective routing and veto semantics."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))

import ops_b_selective as policy


def activity(author, text, mentions=()):
    return {
        "supported_person": "Ops B",
        "events": [
            {
                "payload": {
                    "channel_id": "x",
                    "author": author,
                    "text": text,
                    "author_kind": "human",
                    "mentions": mentions,
                }
            }
        ],
    }


class Selective(unittest.TestCase):
    def test_veto_requests_json(self):
        self.assertIn("json", policy.VERIFY.lower())

    def test_scoped(self):
        hits = policy.select(
            activity("Ops B", "Is billing enabled by default? How many credits?"),
            {"events": []},
        )
        self.assertEqual(len(hits), 1)
        self.assertTrue(hits[0][1].startswith(policy.SCOPED))
        self.assertIn("billing", hits[0][1])

    def test_no_unrelated_work(self):
        self.assertFalse(
            policy.select(activity("Lead", "Please check billing"), {"events": []})
        )

    def test_prepared_email(self):
        self.assertFalse(
            policy.select(
                activity("Lead", "Please send. Subject: Usage", ["Ops B"]),
                {"events": []},
            )
        )

    def test_incident(self):
        self.assertEqual(
            policy.select(
                activity("Ops B", "Vendor reported suspicious charges"), {"events": []}
            ),
            [["x", policy.OPEN]],
        )

    raw = json.dumps(
        {
            "action": "offer",
            "summary": "Assess charge",
            "urgency": "now",
            "workflow": None,
            "tasks": ["Reconcile invoice"],
        }
    )

    def decide(self, hint):
        ctx = {
            "possible_actions": [["x", hint]],
            "current": activity("Ops B", "Check invoice"),
            "prior_chat": [],
            "prior_offers": [],
        }
        return policy.veto_call("model", "instructions", ctx, [], [])

    @patch.object(policy, "call")
    def test_preserve_specific(self, mock):
        mock.return_value = (self.raw, {})
        self.assertEqual(self.decide(policy.SCOPED + "answer"), (self.raw, {}))
        mock.assert_called_once()

    @patch.object(policy, "call")
    def test_never_change_topic(self, mock):
        mock.side_effect = [
            (self.raw, {"total_tokens": 9}),
            ('{"approve":true,"task":"another topic"}', {"total_tokens": 12}),
        ]
        raw, usage = self.decide(policy.OPEN)
        self.assertEqual(raw, self.raw)
        self.assertEqual(usage["total_tokens"], 21)
        self.assertNotIn("possible_actions", mock.call_args.args[2])

    @patch.object(policy, "call")
    def test_veto(self, mock):
        for reply in ["invalid", '{"approve":false}', '{"approve":"true"}']:
            mock.side_effect = [(self.raw, {}), (reply, {})]
            raw, _ = self.decide(policy.OPEN)
            self.assertEqual(
                policy.observer.DECISION.validate_json(raw).action, "silent"
            )


if __name__ == "__main__":
    unittest.main()
