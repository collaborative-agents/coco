import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
from ops_b_agent import MODES, PERSON, route


def chat(text="", channel="test", author=PERSON, kind="human", quoted=""):
    return dict(
        supported_person=PERSON,
        events=[
            dict(
                payload=dict(
                    text=text,
                    channel_id=channel,
                    author=author,
                    author_kind=kind,
                    quoted=dict(text=quoted),
                )
            )
        ],
    )


class OpsBTests(unittest.TestCase):
    def test_role_and_bot_guard(self):
        for mode in MODES:
            self.assertFalse(
                route(chat("Ops B billing default", kind="bot"), chat(), mode)
            )
            with self.assertRaises(ValueError):
                route(dict(chat(), supported_person="Other"), chat(), mode)

    def test_delayed_scope_is_channel_specific(self):
        prior = chat("不同级别限制，超标邮件提醒", author="peer")
        reply = chat("按配额，涉及存储、带宽", author="engineer")
        hints = route(reply, prior, "focused")
        self.assertEqual(len(hints), 1)
        self.assertIn("first-phase plan", hints[0][1])
        self.assertFalse(route(reply, chat("超标", channel="different"), "focused"))

    def test_credit_policy(self):
        for mode in MODES:
            hints = route(chat("GO 一周包含多少个credits？"), chat(), mode)
            self.assertIn("numeric allowance", hints[0][1])
            self.assertFalse(route(chat("大家好", author="peer"), chat(), mode))

    def test_quoted_commitment(self):
        self.assertFalse(route(chat("好的"), chat(), "focused"))
        hints = route(chat("好的", quoted="可以拉个群？"), chat(), "focused")
        self.assertIn("first response", hints[0][1])

    def test_vendor_escalation(self):
        notice = chat("异常消耗，vendor api usage spike")
        self.assertFalse(route(notice, chat(), "focused"))
        self.assertIn("incremental loss", route(notice, chat(), "operations")[0][1])
