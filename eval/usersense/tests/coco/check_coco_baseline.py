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
        self.assertIn("Received 1 preference examples", log)
        self.assertIn("Processing demo/day-2/w2", log)
        self.assertIn("Window 2 complete | demo/day-2/w2", log)
        self.assertIn("Answered recall after 2 windows", log)

    @patch.dict(os.environ, {"OBSERVER_MODEL": "test"})
    def test_support_labels_and_workflow_resumption(self):
        role_replies = {
            "self_evolving_memory.generate": {"need_support": "no"},
            "self_evolving_memory.reflect": {"reflection": "Help before calls."},
            "self_evolving_memory.curate": {
                "ops": [
                    {
                        "op": "add",
                        "section": "when_to_support",
                        "content": "Offer help before calls.",
                    }
                ]
            },
            "self_evolving_memory.infer": {
                "insights": [
                    {
                        "section": "when_to_support",
                        "content": "Offer help before calls.",
                        "example_bullet_ids": ["m-001"],
                    }
                ]
            },
        }

        def role_reply(messages, *, operation, **kwargs):
            return json.dumps(role_replies[operation])

        for adaptation in ("day1", "none"):
            with self.subTest(adaptation=adaptation):
                agent = CocoBaseline(adaptation)
                # Day one, another workflow, then a return to the original workflow.
                replies = [
                    {
                        "current_task": "Prepare the guide",
                        "workflow": {"id": "w1", "goal": "Prepare guide"},
                    },
                    {"should_intervene": False},
                    {
                        "current_task": "Join a call",
                        "workflow": {"id": "w2", "goal": "Team call"},
                    },
                    {"should_intervene": True, "urgency": "now"},
                    {"current_task": "Edit the guide", "workflow": {"id": "w1"}},
                    {"should_intervene": True, "urgency": "can_wait"},
                ]
                with (
                    patch(
                        "personalization.memory.roles._complete_role",
                        side_effect=role_reply,
                    ) as roles,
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
                    self.assertEqual(agent.predict(event("one"))["support"], [])
                    agent.learn_preferences(
                        {
                            "payload": {
                                "examples": [
                                    {
                                        "id": "one",
                                        "trigger_ids": ["one"],
                                        "worth_raising": True,
                                        "candidate_tasks": ["Day-one annotated task"],
                                        "urgency": "can_wait",
                                    }
                                ]
                            }
                        }
                    )
                    fit_calls = roles.call_count
                    self.assertEqual(fit_calls, 4 if adaptation == "day1" else 0)
                    if fit_calls:
                        gen_input = roles.call_args_list[0].args[0][1]["content"][0][
                            "text"
                        ]
                        self.assertIn("Recording guide", gen_input)
                        self.assertNotIn("Day-one annotated task", gen_input)
                        reflect_input = roles.call_args_list[1].args[0][1]["content"]
                        self.assertIn("Day-one annotated task", reflect_input)
                        self.assertIn("can_wait", reflect_input)
                    call = agent.predict(event("two", "day-2"))
                    guide = agent.predict(event("three", "day-2"))
                self.assertEqual(roles.call_count, fit_calls)
                self.assertEqual(call["workflow"]["id"], "w2")
                self.assertEqual(call["support"][0]["urgency"], "now")
                self.assertEqual(
                    guide["workflow"], {"id": "w1", "goal": "Prepare guide"}
                )
                self.assertEqual(
                    guide["support"],
                    [{"tasks": ["Complete the notes"], "urgency": "can_wait"}],
                )
                # Both support calls can learn from feedback. The workflow observer
                # sees its own catalog independently of the adaptation setting.
                for model_call in (
                    observe.call_args_list[-1],
                    tutor.call_args_list[-1],
                ):
                    self.assertEqual(
                        "Offer help before calls." in model_call.args[0],
                        adaptation == "day1",
                    )
                    self.assertNotIn("Day-one annotated task", model_call.args[0])
                self.assertNotIn(
                    "Offer help before calls.", observe.call_args_list[-2].args[0]
                )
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
    def test_quiet_training_runs_observer_and_resumes_judging_at_feedback(self):
        for adaptation in ("day1", "none"):
            with self.subTest(adaptation=adaptation):
                agent = CocoBaseline(adaptation, quiet_training=True)
                replies = [
                    ('{"workflow":{"id":"w","goal":"Prepare guide"}}', None),
                    ('{"workflow":{"id":"w"}}', None),
                    ('{"should_intervene":false}', None),
                ]
                with (
                    patch(
                        "sensing.segment_processor._observe", side_effect=replies
                    ) as observe,
                    patch("personalization.memory.SelfEvolvingLearner.learn") as learn,
                ):
                    learn.return_value.bullets = {}
                    pred = agent.predict(event("one"))
                    self.assertEqual(observe.call_count, 1)
                    self.assertEqual(pred["workflow"]["id"], "w")
                    self.assertEqual(pred["support"], [])
                    agent.learn_preferences(
                        {
                            "payload": {
                                "examples": [
                                    {
                                        "id": "one",
                                        "trigger_ids": ["one"],
                                        "worth_raising": True,
                                        "candidate_tasks": ["Write notes"],
                                    }
                                ]
                            }
                        }
                    )
                    if adaptation == "day1":
                        (moment,) = learn.call_args.args[0]
                        self.assertEqual(moment.target_suggestion, "Write notes")
                        self.assertIn("Prepare guide", moment.observer_output)
                    else:
                        learn.assert_not_called()
                    agent.predict(event("two"))
                    self.assertEqual(observe.call_count, 3)
                    self.assertIn(
                        "should_intervene", observe.call_args.kwargs["system_prompt"]
                    )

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
