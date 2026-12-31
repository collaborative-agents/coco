"""Check PARE dependency matching without requiring the simulator in UserSense."""

import json
import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace

project = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "scripts/export_pare.py")
)["project"]


def event(key, tick, function, content, *dependencies):
    ui = function in {"send_message_to_user", "accept_proposal"}
    return SimpleNamespace(
        event_id=key,
        event_time=tick,
        dependencies=dependencies,
        event_type=SimpleNamespace(name="AGENT"),
        app_class_name=lambda: "PAREAgentUserInterface" if ui else "Messages",
        app_name=lambda: "Messages",
        function_name=lambda: function,
        failed=lambda: False,
        get_args=lambda: {"self": "hidden state", "content": content},
        metadata=SimpleNamespace(return_value=content),
    )


class PareExport(unittest.TestCase):
    def test_offers_require_an_acceptance_dependency(self):
        first = event(1, 1, "read", "first")
        offer = event(2, 3, "send_message_to_user", "private offer")
        notice = event(3, 4, "send_message_to_user", "hidden notice")
        reply = event(4, 5, "accept_proposal", "hidden reply", offer)
        last = event(5, 6, "read", "hidden future")
        events = [first, offer, notice, reply, last]
        scenario = SimpleNamespace(scenario_id="private name", events=events)
        rows = project(scenario, events)["windows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["proposals"], ["private offer"])
        self.assertNotIn("hidden", json.dumps(rows))
        self.assertNotIn("private", json.dumps(rows[0]["events"]))
        reply.dependencies = []
        with self.assertRaisesRegex(ValueError, "Unresolved proposal"):
            project(scenario, events)

    def test_same_tick_reminder_and_two_offers(self):
        first = event(1, 80, "send_message_to_user", "first")
        second = event(5, 85, "send_message_to_user", "second")
        events = [
            first,
            event(2, 80.001, "get_due_reminders", "meeting"),
            event(3, 81, "accept_proposal", "ok", first),
            event(4, 83, "read", "calendar"),
            second,
            event(6, 87, "accept_proposal", "ok", second),
        ]
        rows = project(SimpleNamespace(scenario_id="test", events=events), events)[
            "windows"
        ]
        self.assertEqual(
            [(r["time"], r["proposals"]) for r in rows],
            [(80, ["first"]), (83, ["second"])],
        )
