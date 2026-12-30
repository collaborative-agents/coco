import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
from qa_c_agent import ME, MODES, routes


def event(author, text, channel="dev", kind="human", mentions=()):
    return {
        "payload": dict(
            author=author,
            text=text,
            channel_id=channel,
            author_kind=kind,
            mentions=list(mentions),
        )
    }


def activity(*events):
    return dict(supported_person=ME, events=list(events))


class QACTests(unittest.TestCase):
    def test_cross_channel_isolation(self):
        separate = activity(event(ME, "复现步骤"), event(ME, "报错", channel="infra"))
        self.assertFalse(routes(separate, "precise"))
        together = activity(event(ME, "复现步骤"), event(ME, "报错"))
        self.assertEqual(routes(together, "precise")[0][0], "dev")

    def test_unrelated_traffic(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                self.assertFalse(
                    routes(activity(event("bot", "@QA C 需要监控", kind="bot")), mode)
                )
                self.assertFalse(
                    routes(activity(event("QA D", "@QA D 需要监控")), mode)
                )
                self.assertRaises(
                    ValueError, routes, dict(supported_person="QA D", events=[]), mode
                )

    def test_monitoring_assignment(self):
        for text in ["请设置监控", "Draft an alert rule"]:
            self.assertTrue(
                routes(activity(event("A", text, mentions=[ME])), "precise")
            )
        self.assertFalse(routes(activity(event("A", "@QA C 监控加上了")), "precise"))

    def test_gate_differences(self):
        blocked = activity(event(ME, "Please help. Test fails with 500."))
        self.assertFalse(routes(blocked, "precise"))
        self.assertTrue(routes(blocked, "ownership"))
        check = activity(event(ME, "Can you help?"))
        self.assertFalse(routes(check, "ownership"))
        self.assertTrue(routes(check, "coverage"))

    def test_rollout_and_reconciliation(self):
        self.assertIn(
            "Reconcile",
            routes(activity(event(ME, "可以先忽略这个问题")), "precise")[0][1],
        )
        self.assertIn(
            "go/no-go",
            routes(activity(event(ME, "建议先修完再对外部用户灰度")), "precise")[0][1],
        )
