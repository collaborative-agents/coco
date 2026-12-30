import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
from manager_agent import routes


def activity(author="Manager A", text="", channel="a"):
    return dict(
        supported_person="Manager A",
        events=[
            dict(
                payload=dict(
                    author_kind="human", author=author, channel_id=channel, text=text
                )
            )
        ],
    )


class ManagerPolicyTests(unittest.TestCase):
    def test_cross_window(self):
        request = activity(text="请联系开发者，拉群 support")
        for ch in ["a", "b"]:
            reply = activity("Ops B", "好的，拉群", ch)
            found = routes(reply, request, "targeted")
            self.assertEqual(bool(found), ch == "a")

    def test_threshold(self):
        previous = dict(events=[])
        found = routes(activity(text="超过7天均值20%就报警"), previous, "targeted")
        self.assertTrue(any("threshold" in play for ch, play in found))
        self.assertFalse(routes(activity(text="收到"), previous, "targeted"))

    def test_bound_person(self):
        wrong = activity()
        wrong["supported_person"] = "Engineer E"
        with self.assertRaises(ValueError):
            routes(wrong, dict(events=[]), "balanced")

    def test_bot_exclusion(self):
        bot = activity(text="超过7天均值20%就报警")
        bot["events"][0]["payload"]["author_kind"] = "bot"
        self.assertFalse(routes(bot, dict(events=[]), "semantic"))


class RefinedManagerTests(unittest.TestCase):
    def test_defer_scope(self):
        from manager_refined import refine

        request = activity(text="要对用量做限制，超过的提醒")
        response = activity("Member", "计费配额包括带宽")
        self.assertEqual(refine(request, {"events": []}, "scoped"), [])
        self.assertTrue(refine(response, request, "scoped"))

    def test_manager_budget_is_local(self):
        from unittest.mock import patch
        from manager_policy import call
        from usersense.inference import complete
        import os

        with (
            patch.dict(os.environ, HOSTED_VLLM_API_BASE="http://localhost"),
            patch("usersense.inference.httpx.post") as post,
        ):
            post.return_value.status_code = 200
            post.return_value.json.return_value = {
                "choices": [{"message": {"content": "{}"}}],
                "usage": {},
            }
            call("m", "instructions", {}, [], [])
            self.assertEqual(
                post.call_args.kwargs["json"]["max_completion_tokens"], 4096
            )
            complete("http://localhost", "judge", "", [])
            self.assertEqual(
                post.call_args.kwargs["json"]["max_completion_tokens"], 1500
            )
