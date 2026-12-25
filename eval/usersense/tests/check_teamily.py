"""Two synthetic days of private-assistant replay, without chat exports or a provider."""

import json
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from usersense.data.episode import prepare
from usersense.metrics.proactive_support import SupportEvaluator
from usersense.metrics.report import grade
from usersense.protocol import recorded_activities

DAY = 86_400_000_000_000
ROOT = Path(__file__).resolve().parents[1]


def sample(subject):
    def write(path, items):
        (subject / path).write_text("".join(json.dumps(i) + "\n" for i in items))

    (subject / "snapshot").mkdir(parents=True)
    write("snapshot/snapshot.json", [{"supported_person": {"id": "Alex"}}])
    days = []
    for day in (1, 2):
        entry = dict(
            day=day,
            events=f"events{day}",
            proactive_support_steps=f"steps{day}",
            proactive_opportunities=f"cards{day}",
        )
        days.append(entry)
        offset = (day - 1) * DAY
        keys = [f"w{day}a", f"w{day}b"]
        write(
            entry["events"],
            [
                dict(
                    event_id=f"e{key}",
                    session_time_ns=offset + i * 100,
                    payload={"type": "message", "text": key},
                )
                for i, key in enumerate(keys)
            ],
        )
        write(
            entry["proactive_support_steps"],
            [
                dict(
                    window_id=key,
                    start_ns=offset + i * 100,
                    end_ns=offset + (i + 1) * 100,
                    final_need_support="yes" if day == 1 else "no",
                )
                for i, key in enumerate(keys)
            ],
        )
        delivery = dict(
            channel_id="dm:Alex", recipient_ids=["Alex"], candidate_ids=["g"]
        )
        common = dict(
            issue="Private rubric",
            start_ns=0,
            end_ns=100,
            candidate_tasks=[dict(id="g", goal="Draft")],
        )
        resolution = dict(kind="resolved", from_event_id="ew2b", reason="Already sent")
        cards = [
            dict(
                **common,
                opportunity_id="a",
                urgency="can wait",
                windows=keys[:1],
                rubric=dict(deliveries=[delivery], constraints=[resolution]),
            ),
            dict(
                **common,
                opportunity_id="b",
                urgency="now",
                windows=keys,
                rubric=dict(deliveries=[delivery]),
            ),
        ]
        write(entry["proactive_opportunities"], cards if day == 1 else [])
    write("index.json", [dict(supported_person="Alex", days=days)])


class TeamilyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.subject = Path(tmp.name) / "ep_01"
        sample(self.subject)

    def test_harbor_slice(self):
        build = runpy.run_path(str(ROOT / "harbor/build_task.py"))["build"]
        task = self.subject.parent / "task"
        build(
            self.subject.parent,
            self.subject.name,
            task,
            "day-2",
            dataset="teamily",
            start_window=2,
        )
        events = task / "environment/replay/events.jsonl"
        (point,) = recorded_activities(events, "teamily")
        activity = point["payload"]["activity"]
        self.assertEqual(activity["snapshot"]["supported_person"]["id"], "Alex")
        self.assertEqual([e["event_id"] for e in activity["events"]], ["ew2b"])
        self.assertEqual(point["day_start_offset_ms"], 86400000)
        self.assertNotIn("Private rubric", events.read_text())

    @patch("usersense.metrics.judge.complete")
    def test_overlap_deadline_credit_and_resolution(self, complete):
        case, events = prepare(
            self.subject,
            dataset="teamily",
            task_judge={"model": "mock", "endpoint": "stub"},
        )
        self.assertNotIn("Private rubric", json.dumps(events))
        self.assertNotIn("ew2b", json.dumps(events[:-1]))
        evaluator = SupportEvaluator(case)
        rows = []
        for point, card, reward in zip(
            events, [2, None, 1, 1], [1, -1, 1, -1], strict=True
        ):
            resolved = point is events[-1]
            complete.return_value = (
                json.dumps(
                    dict(
                        card=card,
                        candidate=1 if card else None,
                        reward=reward,
                        exception="resolved" if resolved else None,
                        evidence_ids=[point["id"]] if resolved else [],
                        reason="test",
                    )
                ),
                {},
            )
            rows.append(
                evaluator.evaluate(
                    dict(
                        type="prediction",
                        trigger_id=point["id"],
                        support=[{"tasks": ["Draft"], "urgency": "now"}],
                    )
                )
            )
            request = json.loads(complete.call_args.args[3][1]["content"])
            self.assertEqual(
                [c["card"] for c in request["cards"]],
                [1, 2] if point is events[0] else [1],
            )
            self.assertNotIn(2, request["credited_cards"])
            self.assertEqual("Already sent" in json.dumps(request), resolved)
        self.assertIn(1, request["credited_cards"])
        rewards, report = grade(case, rows)
        self.assertEqual(rewards["coverage"], 1)
        self.assertEqual(
            report["proactive_support"]["accepted_offsets"][1]["offset_seconds"], 86400
        )
        self.assertEqual(complete.call_count, 4)
        rows[-1]["match"].update(exception=None, evidence_ids=[])
        with self.assertRaisesRegex(ValueError, "active timing constraint"):
            grade(case, rows)

    def test_no_group_only_offers(self):
        path = self.subject / "cards1"
        path.write_text(path.read_text().replace("dm:Alex", "group"))
        with self.assertRaisesRegex(ValueError, "Unsupported delivery"):
            prepare(self.subject, dataset="teamily")
