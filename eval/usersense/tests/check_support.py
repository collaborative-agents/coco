"""First-day support feedback and held-out window-level metrics."""

import json
import subprocess
import sys
import unittest
from functools import partial
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from usersense.metrics.proactive_support import (
    proactive_support_metrics,
    score_proactive_support,
)
from usersense.metrics.task_match import judge_window_matches, semantic_matches
from usersense.models.events import PreferenceFeedback

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class SupportTest(unittest.TestCase):
    def test_offer_and_task_scores_have_separate_denominators(self):
        def window(ref, tasks, training=False):
            return score_proactive_support(
                {
                    "trigger_id": "w",
                    "support": [{"tasks": tasks, "urgency": "now"}] if tasks else [],
                },
                ref,
                training,
            )

        yes = {
            "worth_raising": True,
            "candidate_tasks": ["Draft a reply", "Send the notes"],
        }
        no = {"worth_raising": False, "candidate_tasks": ["Send the notes"]}
        rows = [
            window(yes, [], True),
            window(None, ["Draft a reply"]),
            window(yes, ["Something else", "Send THE notes!"]),
            window(yes, []),
            window(no, ["Send the notes"]),
            window(no, []),
            window({"worth_raising": True}, ["Draft a reply"]),
        ]
        metrics = proactive_support_metrics(rows)
        self.assertEqual([metrics[k] for k in ("tp", "fp", "fn", "tn")], [2, 1, 1, 1])
        self.assertAlmostEqual(metrics["offer_f1"], 2 / 3)
        self.assertEqual(metrics["candidate_windows"], 2)
        self.assertNotIn("first_candidate_match_rate", metrics)
        self.assertNotIn("first_candidate_hits", metrics)
        self.assertNotIn("first_candidate_match", rows[2])
        self.assertEqual(metrics["any_candidate_match_rate"], 0.5)
        self.assertIsNone(proactive_support_metrics([window(no, [])])["offer_f1"])

    def test_one_offer_covers_only_its_labeled_span(self):
        def row(i, wanted, offer=False, card=None, training=False, failed=False):
            prediction = {
                "trigger_id": f"p/day-1/w{i}",
                "support": [{"tasks": ["Help"]}] if offer else [],
            }
            if failed:
                prediction["output_failure"] = {"kind": "model_error"}
            ref = {"worth_raising": wanted, "opportunity_ids": [card] if card else []}
            return score_proactive_support(prediction, ref, training)

        rows = [
            row(1, False, True),
            row(2, True, True, "a"),
            row(3, True, card="a"),
            row(4, True, card="a"),
        ]
        metrics = proactive_support_metrics(rows)
        self.assertEqual(
            [r["span_offer_outcome"] for r in rows], ["fp", "tp", "tp", "tp"]
        )
        self.assertEqual(metrics["offer_precision"], 3 / 4)
        self.assertEqual(metrics["offer_recall"], 1)
        self.assertEqual(metrics["offer_f1"], 6 / 7)
        self.assertEqual(metrics["opportunity_f1"], 2 / 3)
        self.assertEqual(metrics["false_alarm_rate"], 1 / 2)
        self.assertEqual(metrics["strict_window_f1"], 2 / 5)

        rows.extend(
            [
                row(5, True, True, "b", training=True),
                row(6, True, card="b"),
                row(7, False, failed=True),
                row(8, True, card="a", failed=True),
            ]
        )
        metrics = proactive_support_metrics(rows)
        self.assertEqual(metrics["opportunity_count"], 2)
        self.assertEqual(metrics["opportunity_hits"], 1)
        self.assertEqual(metrics["fn"], 2)
        self.assertEqual((metrics["wrong_yes"], metrics["all_yes"]), (1, 2))
        self.assertIsNone(
            proactive_support_metrics([row(1, False, failed=True)])["false_alarm_rate"]
        )

    def test_episode_matching_and_boundaries(self):
        def row(day, tasks, offer=False, failed=False, training=False):
            ref = (
                None
                if tasks is None
                else {"worth_raising": bool(tasks), "candidate_tasks": tasks}
            )
            pred = {
                "trigger_id": day + "/w",
                "support": [{"tasks": ["other"]}] if offer else [],
            }
            if failed:
                pred["output_failure"] = {"kind": "invalid_output"}
            return score_proactive_support(pred, ref, training)

        rows = [
            row("p/day-1", ["A", "B"]),
            row(
                "p/day-1", ["b!", "C"], offer=True
            ),  # direct hit on the shared B episode
            row("p/day-1", ["C"]),  # no common task across all three
            row("p/day-1", []),
            row("p/day-1", [], offer=True),  # two windows late for C
            row("p/day-1", [], offer=True),  # duplicate/outside tolerance
            row("p/day-2", ["D"]),  # day boundary
            row("p/day-2", [], failed=True),  # charged, never credited
            row("p/day-2", None),
            row("p/day-2", [], offer=True),
            row("p/day-2", ["E"], training=True),
            row("p/day-2", ["F"]),
        ]
        scores = proactive_support_metrics(iter(rows))
        self.assertEqual((scores["episode_count"], scores["episode_hits"]), (4, 2))
        self.assertEqual(scores["episode_precision"], 2 / 5)
        self.assertEqual(scores["episode_recall"], 2 / 4)
        self.assertEqual(scores["episode_f1"], 4 / 9)
        self.assertIsNone(proactive_support_metrics([])["episode_f1"])

    def test_urgency_uses_the_first_offer_on_heldout_positive_windows(self):
        def window(urgencies, label, *, wanted=True, training=False):
            offers = [{"tasks": ["Other task"], "urgency": u} for u in urgencies]
            return score_proactive_support(
                {"trigger_id": "w", "support": offers},
                {"worth_raising": wanted, "urgency": label},
                training,
            )

        rows = [
            window(["can_wait"], "can_wait"),
            window(["can_wait", "now"], "now"),
            window([], "now"),
            window(["now"], "now", training=True),
            window(["now"], "now", wanted=False),
            window(["now"], None),
        ]
        self.assertEqual(
            [r["urgency_correct"] for r in rows], [True, False, False, None, None, None]
        )
        summary = proactive_support_metrics(rows)
        self.assertEqual(summary["urgency_windows"], 3)
        self.assertEqual(summary["urgency_offers"], 2)
        self.assertEqual(summary["urgency_hits"], 1)
        self.assertEqual(summary["urgency_accuracy"], 1 / 3)
        self.assertEqual(summary["urgency_accuracy_when_offered"], 1 / 2)
        self.assertIsNone(
            proactive_support_metrics(rows[2:])["urgency_accuracy_when_offered"]
        )
        self.assertIsNone(proactive_support_metrics(rows[3:])["urgency_accuracy"])

    def test_harbor_judge_keeps_exact_scores_on_failure(self):
        config = {"provider": "openai", "endpoint": "http://judge/v1", "model": "judge"}
        ref = {"worth_raising": True, "candidate_tasks": ["Write a note"]}

        def window(tid, tasks):
            return score_proactive_support(
                {"trigger_id": tid, "support": [{"tasks": tasks}] if tasks else []},
                ref,
                False,
            )

        windows = [
            window("exact", ["Write a note"]),
            window("silent", []),
            window("other", ["Draft a memo"]),
        ]
        contexts = {w["trigger_id"]: {"activity": {"app": "editor"}} for w in windows}
        with patch(
            "usersense.metrics.task_match.semantic_matches", return_value=[True]
        ) as judge:
            metrics = judge_window_matches(windows, contexts, config)
            self.assertEqual(judge.call_count, 1)
            self.assertEqual(judge.call_args.args[-1], contexts["other"])
            self.assertEqual(metrics["semantic_candidate_match_rate"], 2 / 3)
        with patch(
            "usersense.metrics.task_match.semantic_matches",
            side_effect=ValueError("bad judge output"),
        ) as judge:
            metrics = judge_window_matches(windows, contexts, config)
            self.assertEqual(judge.call_count, 3)
            self.assertEqual(metrics["task_judge_errors"], 1)
            self.assertIsNone(metrics["semantic_candidate_match_rate"])
            self.assertIsNone(windows[-1]["semantic_candidate_match"])
            self.assertEqual(
                [w["any_candidate_match"] for w in windows], [True, False, False]
            )

    def test_semantic_judge_grades_only_heldout_nonexact_offers(self):
        ref = {"worth_raising": True, "candidate_tasks": ["Send the notes"]}
        pred = {
            "trigger_id": "w",
            "support": [{"tasks": ["Email the notes", "Delete them"]}],
        }
        response = {"choices": [{"message": {"content": '{"matches":[true,false]}'}}]}
        judge = partial(
            semantic_matches, "http://localhost:8080/v1", "test-judge", timeout=5
        )
        with patch(
            "usersense.metrics.task_match.urlopen",
            return_value=BytesIO(json.dumps(response).encode()),
        ) as call:
            self.assertIsNone(
                score_proactive_support(pred, ref, True, judge)["any_candidate_match"]
            )
            exact = {
                "trigger_id": "w",
                "support": [{"tasks": ["Other", "Send the notes!"]}],
            }
            self.assertTrue(
                score_proactive_support(exact, ref, False, judge)["any_candidate_match"]
            )
            call.assert_not_called()
            row = score_proactive_support(pred, ref, False, judge)
        self.assertTrue(row["any_candidate_match"])
        call.assert_called_once()
        request = call.call_args.args[0]
        content = json.loads(json.loads(request.data)["messages"][1]["content"])
        self.assertEqual(
            content,
            {
                "suggestions": ["Email the notes", "Delete them"],
                "candidates": ["Send the notes"],
            },
        )
        with patch(
            "usersense.metrics.task_match.urlopen",
            return_value=BytesIO(b'{"choices":[]}'),
        ):
            with self.assertRaisesRegex(ValueError, "Task judge"):
                score_proactive_support(pred, ref, False, judge)

    def test_feedback_is_delivered_before_later_decisions_and_heldout_tasks_are_private(
        self,
    ):
        cli = [
            sys.executable,
            "-m",
            "usersense.cli",
            "--data",
            str(Path(__file__).parent / "fixtures"),
            "--persona",
            "demo",
        ]
        events = [
            json.loads(line)
            for line in subprocess.check_output(
                cli + ["--all-days", "--preview"]
            ).splitlines()
        ]
        self.assertEqual(
            [e["kind"] for e in events],
            [
                "activity",
                "preference_feedback",
                "activity",
                "preference_feedback",
                "activity",
            ],
        )
        for activity, feedback, wanted in [
            (events[0], events[1], True),
            (events[2], events[3], False),
        ]:
            PreferenceFeedback.model_validate(feedback)
            [label] = feedback["payload"]["examples"]
            self.assertEqual(label["trigger_ids"], [activity["id"]])
            self.assertEqual(label["worth_raising"], wanted)
        self.assertNotIn("Complete the backup section", json.dumps(events))
        # This adapter can only produce the right decision if it receives the training
        # labels and retains state. It reads its inputs from stdin.
        worker = """
import json,sys
seen = set()
example_task = None
for line in sys.stdin:
    e = json.loads(line)
    if e["type"] == "start":
        reply = {"type":"ready","in_reply_to":e["id"]}
    elif e["kind"] == "preference_feedback":
        examples = e["payload"]["examples"]
        assert all(set(x["trigger_ids"]) <= seen for x in examples)
        example_task = next((x["candidate_tasks"][0] for x in examples if x["worth_raising"]), example_task)
        continue
    elif e["kind"] == "activity":
        seen.add(e["id"])
        offers = [{"tasks":[example_task.upper() + "!"],"urgency":"now"}] if example_task else []
        reply = {"type":"prediction","trigger_id":e["id"],"support":offers}
    else:
        reply = {"type":"answer","trigger_id":e["id"],"fields":{"app":None}}
    print(json.dumps(reply),flush=True)
"""
        for selection in (["--all-days"], ["--day", "day-2", "--point", "1"]):
            with self.subTest(selection=selection):
                result = json.loads(
                    subprocess.check_output(
                        cli + selection + ["--agent", sys.executable, "-c", worker]
                    )
                )
                summary = result["proactive_support"]
                self.assertEqual(summary["feedback_examples"], 2)
                self.assertEqual(summary["tp"], 1)
                self.assertEqual(summary["fn"], 0)
                self.assertEqual(summary["tn"], 0)
                self.assertEqual(summary["offer_f1"], 1)
                self.assertEqual(summary["any_candidate_match_rate"], 1)
                self.assertEqual(summary["urgency_windows"], 1)
                self.assertEqual(
                    summary["urgency_accuracy"], 0
                )  # Offered now, labeled can_wait.
