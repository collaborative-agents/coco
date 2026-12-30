"""Tests for shared opportunity detection and personal thresholds."""

import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
from pooled_agent import Detection, choose, key
from pooled_fit import pool, requests
from pooled_run import BASE, calibrate


def case(me):
    return dict(
        supported_person=me,
        windows=[
            dict(observation=dict(snapshot=dict(supported_person=dict(persona="role"))))
        ],
        days={
            "d": dict(
                cards=[
                    dict(
                        shared_opportunity_id="shared",
                        issue="need",
                        candidates=["help"],
                        rubric={"must_match": ["action"]},
                    )
                ]
            )
        },
    )


def event(number, person="A", kind="human"):
    payload = dict(author_kind=kind, channel_id="C", text=str(number), author="A")
    return dict(
        id=str(number),
        payload=dict(
            activity=dict(
                supported_person=person, events=[dict(wall_time="now", payload=payload)]
            )
        ),
    )


class PoolTest(unittest.TestCase):
    def test_deduplicate_beneficiaries(self):
        data = pool([case("A"), case("B")])
        self.assertEqual(len(data["examples"]), 1)
        self.assertEqual(data["examples"][0]["beneficiaries"], ["A", "B"])

    def test_prefix_only(self):
        short = list(requests([event(1)], {}))
        extended = list(requests([event(1), event(2)], {}))
        self.assertEqual(short[0], extended[0])
        self.assertEqual(extended[1][1]["recent"], short[0][1]["current"])

    def test_public_context_key(self):
        def digest(person, number):
            return key("model", next(requests([event(number, person)], {}))[1])

        self.assertEqual(digest("A", 1), digest("B", 1))
        self.assertNotEqual(digest("A", 1), digest("A", 2))

    def test_automated_messages_preserved_in_history(self):
        first, second = requests([event(1, kind="bot"), event(2)], {})
        self.assertIsNone(first[1])
        self.assertEqual(second[1]["recent"][0][3], "1")

    def test_personal_selection(self):
        tasks = Detection.model_validate(
            {
                "candidates": [
                    dict(
                        evidence="now",
                        task="Check billing totals",
                        confidence=4,
                        fit={"A": 5, "B": 2},
                    ),
                    dict(
                        evidence="later",
                        task="Check monitoring levels",
                        confidence=4,
                        fit={"B": 5},
                    ),
                ]
            }
        )
        self.assertEqual(choose(tasks, "A", BASE), "Check billing totals")
        self.assertEqual(choose(tasks, "B", BASE), "Check monitoring levels")
        self.assertIsNone(choose(tasks, "C", BASE))

    def test_calibration(self):
        self.assertEqual(calibrate([]), BASE)
        rule = calibrate([(5, 5, 1), (5, 4, -1), (4, 5, -1)])
        self.assertEqual(rule, dict(confidence=5, fit=5, total=10))
