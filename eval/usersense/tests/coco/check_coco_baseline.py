"""Exercise the Coco adapter's prediction and adaptation paths without model calls."""

import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch

from coco_baseline import CocoBaseline, main


def event(ident, day="day-1"):
    return {
        "id": ident,
        "day": day,
        "at_ms": 1000,
        "payload": {"activity": {"app": "Editor", "title": "Recording guide"}},
    }


class CocoBaselineTest(unittest.TestCase):
    def test_progress_goes_to_stderr_and_counts_only_predictions(self):
        messages = [
            {"type": "start", "id": "run"},
            {"type": "trigger", "kind": "activity", **event("demo/day-1/w1")},
            {
                "type": "trigger",
                "kind": "preference_feedback",
                "day": "day-1",
                "payload": {"examples": [{}]},
            },
            {"type": "trigger", "kind": "activity", **event("demo/day-2/w2", "day-2")},
            {"type": "trigger", "kind": "question", "id": "recall"},
        ]
        stdout, stderr = StringIO(), StringIO()
        with (
            patch("sys.argv", ["coco_baseline.py"]),
            patch(
                "sys.stdin", StringIO("".join(json.dumps(m) + "\n" for m in messages))
            ),
            patch("coco_baseline.CocoBaseline") as agent,
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            agent.return_value.predict.side_effect = lambda m: {
                "type": "prediction",
                "trigger_id": m["id"],
                "support": [],
            }
            agent.return_value.answer.return_value = {
                "type": "answer",
                "trigger_id": "recall",
                "fields": {},
            }
            main()
        self.assertEqual(
            [json.loads(line)["type"] for line in stdout.getvalue().splitlines()],
            ["ready", "prediction", "prediction", "answer"],
        )
        log = stderr.getvalue()
        self.assertIn("Window 1 complete | demo/day-1/w1", log)
        agent.return_value.learn_preferences.assert_called_once_with(messages[2])
        self.assertIn("Processing demo/day-2/w2", log)
        self.assertIn("Window 2 complete | demo/day-2/w2", log)
        self.assertIn("Answered recall after 2 windows", log)

    @patch.dict(os.environ, {"OBSERVER_MODEL": "test"})
    def test_offer_feedback_and_workflow_resumption(self):
        agent = CocoBaseline()
        guide = {"id": "w1", "goal": "Prepare guide"}
        replies = [
            {"current_task": "Prepare guide", "workflow": guide},
            {"should_intervene": True, "urgency": "now"},
            {
                "current_task": "Join call",
                "workflow": {"id": "w2", "goal": "Team call"},
            },
            {"should_intervene": False},
            {"current_task": "Edit guide", "workflow": {"id": "w1"}},
            {"should_intervene": True, "urgency": "can_wait"},
        ]
        with (
            patch(
                "sensing.segment_processor._observe",
                side_effect=[(json.dumps(r), None) for r in replies],
            ) as observe,
            patch(
                "proactive_tutor.agents.tutor.TutorAgent.tutor_with_metrics",
                return_value=(
                    "<kind>content</kind><title>Complete the notes</title><body>Backup details</body>",
                    None,
                ),
            ) as tutor,
        ):
            first = agent.predict(event("one"))
            self.assertEqual(
                first["support"], [{"tasks": ["Complete the notes"], "urgency": "now"}]
            )
            agent.learn_preferences(
                {"payload": {"examples": [{"id": "one", "feedback": "Reject"}]}}
            )
            self.assertEqual(agent.predict(event("two"))["support"], [])
            last = agent.predict(event("three", "day-2"))
            self.assertEqual(last["workflow"], guide)
            self.assertEqual(last["support"][0]["urgency"], "can_wait")
            for prompt in (observe.call_args.args[0], tutor.call_args.args[0]):
                self.assertIn("Complete the notes", prompt)
                self.assertIn("Reject", prompt)
            self.assertIn("Prepare guide", observe.call_args_list[-2].args[0])

    @patch.dict(os.environ, {"OBSERVER_MODEL": "test"})
    def test_missing_workflow_carries_assignment_until_explicit_null(self):
        guide = {"id": "w1", "goal": "Prepare guide"}
        observations = [
            {},
            {"workflow": guide},
            {},
            {"workflow": None},
            {},
            {"workflow": {"id": "w1"}},
        ]
        replies = [
            (json.dumps(reply), None)
            for observation in observations
            for reply in (
                {"current_task": "Edit guide", **observation},
                {"should_intervene": False},
            )
        ]
        agent = CocoBaseline()
        with patch("sensing.segment_processor._observe", side_effect=replies):
            for i, expected in enumerate([None, guide, guide, None, None, guide]):
                trigger = event(str(i))
                prediction = agent.predict(trigger)
                self.assertEqual(prediction["workflow"], expected)
                self.assertEqual(prediction["support"], [])
                self.assertEqual(
                    agent.current_workflow,
                    expected and expected["id"],
                )

    @patch.dict(os.environ, {"OBSERVER_MODEL": "test"})
    def test_invalid_json_retries_only_the_current_stage(self):
        agent = CocoBaseline()
        replies = [
            '{"current_task":"Review",}',
            '{"current_task":"Review","workflow":{"id":"w","goal":"Review"}}',
            "{should_intervene:false}",
            '{"should_intervene":false}',
        ]
        stderr = StringIO()
        with (
            patch(
                "sensing.segment_processor._observe",
                side_effect=[(raw, None) for raw in replies],
            ) as observe,
            redirect_stderr(stderr),
        ):
            prediction = agent.predict(event("w_0121"))
        self.assertEqual(prediction["workflow"]["id"], "w")
        self.assertEqual(prediction["support"], [])
        self.assertEqual(observe.call_count, 4)
        self.assertIn("w_0121 observer", stderr.getvalue())
        self.assertIn("w_0121 support judge", stderr.getvalue())
        for original, retry in (observe.call_args_list[:2], observe.call_args_list[2:]):
            self.assertTrue(retry.args[0].startswith(original.args[0]))
            self.assertEqual(original.kwargs, retry.kwargs)

    @patch.dict(os.environ, {"OBSERVER_MODEL": "test"})
    def test_persistently_invalid_json_fails_with_window_id(self):
        agent = CocoBaseline()
        with patch(
            "sensing.segment_processor._observe", return_value=("{}", None)
        ) as observe:
            observe.side_effect = [('{"workflow":null}', None)] + [
                ("invalid", None)
            ] * 3
            with (
                redirect_stderr(StringIO()),
                self.assertRaisesRegex(
                    ValueError,
                    "w_0121 support judge returned invalid JSON after 3 attempts",
                ),
            ):
                agent.predict(event("w_0121"))
            self.assertEqual(observe.call_count, 4)

    @patch.dict(os.environ, {"OBSERVER_MODEL": "test"})
    def test_invalid_offer_fails_instead_of_defaulting_to_now(self):
        with patch(
            "sensing.segment_processor._observe",
            side_effect=[
                ('{"workflow":null}', None),
                ('{"should_intervene":true}', None),
            ],
        ):
            with self.assertRaisesRegex(ValueError, "must predict now or can_wait"):
                CocoBaseline().predict(event("bad"))


if __name__ == "__main__":
    unittest.main()
