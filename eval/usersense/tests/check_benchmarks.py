"""Small offline examples of the public benchmark formats."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from usersense.data.episode import prepare
from usersense.data.trajectory import with_media
from usersense.env import UserSenseEnv
from usersense.metrics.judge import Judgment, ProactiveSupportJudge
from usersense.protocol import AgentSession, start_event


class Benchmarks(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def replay(self, dataset, persona, **kwargs):
        subject = self.root / persona
        case, events = prepare(subject, dataset=dataset, **kwargs)
        self.assertEqual(start_event(case["profile"])["modalities"], [dataset])
        self.assertEqual(list(with_media(subject, events, case["profile"])), events)
        self.assertNotIn("secret", json.dumps(events))
        return case["days"]["day-1"]["cards"], events

    def test_proactive(self):
        rows = [
            {
                "observation": {"time": str(i), "event": "typing"},
                "task_status": status,
                "agent_response": {"candidate_task": tasks},
            }
            for i, (status, tasks) in enumerate(
                [(False, ["secret"]), (True, []), (True, ["secret"])]
            )
        ]
        (self.root / "code.json").write_text(json.dumps(rows))
        (self.root / "splits.json").write_text("{}")
        cards, events = self.replay("proactiveagent", "proactiveagent")
        self.assertEqual([c["anchors"] for c in cards], [["3"]])
        self.assertEqual(len(events), 3)
        with self.assertRaises(ValueError):
            prepare(
                self.root / "proactiveagent",
                dataset="proactiveagent",
                profile="foreground+screen",
            )

    def test_automatic_persona(self):
        from usersense.cli import main

        for dataset in ("proactiveagent", "pitch", "pare"):
            args = [
                "usersense",
                "--dataset",
                dataset,
                "--data",
                str(self.root),
                "--preview",
            ]
            with patch("sys.argv", args), patch("usersense.cli.run_persona") as run:
                run.return_value = None
                main()
                run.assert_called_once()
                self.assertEqual(run.call_args.args[1], dataset)
            for flags in (["--persona", "shared"], ["--all-personas"]):
                with (
                    patch("sys.argv", args + flags),
                    patch("sys.stderr"),
                    self.assertRaises(SystemExit),
                ):
                    main()

    def test_shared_session_resets_credit_but_delivers_feedback(self):
        for stem in ("writing", "code"):
            row = {
                "observation": {"time": "1", "event": stem},
                "task_status": True,
                "agent_response": {"candidate_task": ["secret"]},
            }
            (self.root / f"{stem}.json").write_text(json.dumps([row]))
        case, events = prepare(self.root / "proactiveagent", dataset="proactiveagent")
        self.assertEqual(
            [e["payload"]["activity"]["event"] for e in events], ["code", "writing"]
        )
        self.assertNotIn("secret", json.dumps(events))
        self.assertEqual(events[1]["day_start_offset_ms"], 86_400_000)
        self.assertEqual(
            [e["id"] for e in events],
            ["proactiveagent/day-1/1", "proactiveagent/day-2/1"],
        )
        _, selected = prepare(
            self.root / "proactiveagent", day="day-2", dataset="proactiveagent"
        )
        self.assertEqual(selected, events[1:])

        def accept(request):
            self.assertEqual(request.credited_cards, [])
            return Judgment(
                card=1,
                candidate=1,
                exception=None,
                reward=1.0,
                evidence_ids=[request.activity[-1].trigger_id],
                reason="Matched",
            ).check(request), None

        with (
            UserSenseEnv(case, events) as env,
            patch.object(ProactiveSupportJudge, "evaluate", side_effect=accept),
        ):
            session = AgentSession(env, case["profile"])
            batch = session.submit({"type": "ready", "in_reply_to": "start-1"})
            for event in events:
                self.assertEqual(batch["events"][-1]["id"], event["id"])
                batch = session.submit(
                    {
                        "type": "prediction",
                        "trigger_id": event["id"],
                        "workflow": None,
                        "support": [{"tasks": ["secret"], "urgency": "now"}],
                    }
                )
                self.assertEqual(
                    batch["events"][0]["payload"]["examples"][0]["feedback"], "Accept"
                )
            self.assertTrue(batch["done"])
            rewards, _ = env.evaluate_task_performance()
            self.assertEqual(rewards["reward"], 2)

    def test_pitch(self):
        turns = [
            {"turn_number": i, "speaker": "A", "text": "hello"} for i in range(1, 5)
        ]
        items = [
            {
                "conversation_id": "chat",
                "topic": "trip",
                "turns": turns,
                "neutralized_ideal_response": "secret",
                "ground_truth": {
                    "do_not_surface": hidden,
                    "acceptable_windows": [[1, 2], [4, 4]],
                },
            }
            for hidden in (True, False)
        ]
        (self.root / "pitch-benchmark-data.json").write_text(json.dumps(items))
        cards, events = self.replay(
            "pitch", "pitch", day="day-1", start_window=2, count=3
        )
        self.assertEqual(len(events), 3)
        self.assertEqual([c["anchors"] for c in cards], [["2", "4"]])
        items.insert(1, dict(items[0], conversation_id="another", topic="books"))
        (self.root / "pitch-benchmark-data.json").write_text(json.dumps(items))
        _, events = prepare(self.root / "pitch", dataset="pitch")
        self.assertEqual(
            [e["payload"]["activity"]["topic"] for e in events],
            ["trip"] * 4 + ["books"] * 4,
        )

    def test_pare(self):
        ids = [f"secret-{i}" for i in range(143)]
        (self.root / "full.txt").write_text("\n".join(ids))
        rows = [
            json.dumps(
                {
                    "scenario_id": name,
                    "windows": [
                        {"time": 5, "events": [{"app": "Messages"}], "proposals": []},
                        {
                            "time": 8,
                            "events": [{"app": "Contacts"}],
                            "proposals": ["secret offer"],
                        },
                    ],
                }
            )
            for name in ids
        ]
        path = self.root / "full.jsonl"
        path.write_text("\n".join(rows))
        case, events = prepare(self.root / "pare", dataset="pare")
        self.assertEqual(len(case["days"]), 143)
        self.assertEqual(len(events), 286)
        self.assertEqual(events[1]["at_ms"], 4000)
        self.assertNotIn("secret", json.dumps(events))
        self.assertEqual(case["days"]["day-143"]["cards"][0]["source"], ids[-1])
        cards, _ = self.replay("pare", "pare", day="day-1", count=1)
        self.assertEqual(cards, [])
        path.write_text("\n".join(rows[:-1]))
        with self.assertRaisesRegex(ValueError, "143 PARE"):
            prepare(self.root / "pare", dataset="pare")

    def test_knowu_routine_labels(self):
        package = self.root
        self.root = package / "user_logs"
        self.root.mkdir()
        routines = package / "tasks/definitions/routine"
        routines.mkdir(parents=True)
        profiles = package / "user_profile"
        profiles.mkdir()
        (profiles / "user.yaml").write_text("""
user_profile:
  habits:
    custom_battery:
      description: secret battery preference
      action: {settings: [power_saving_mode]}
    unrelated: {description: secret}
""")
        battery = routines / "battery.py"
        battery.write_text("""
raise RuntimeError("Never execute the checkout")
class BatterySaverRoutineTask(BaseRoutineTask):
    TRIGGER_LEVEL = 17
    def __init__(self):
        habit = self._get_habit("custom_battery")
        self._apply_habit_expectation(habit)
""")
        (routines / "weather.py").write_text("""
class MorningWeatherCheckTask(BaseRoutineTask):
    HABIT_KEY = "morning_weather"
    DEFAULTS = {"simulation_datetime": "08:00"}
    def __init__(self):
        habit = self._get_habit(self.HABIT_KEY)
        if habit:
            self.expectation["should_act"] = True
""")
        for persona, label in [("user", "signal"), ("user_noise_25pct", "noise")]:
            row = {
                "time": "08:00",
                "location": "home",
                "action": "reading",
                "label": label,
                "category": "secret",
            }
            (self.root / f"{persona}.json").write_text(json.dumps([row, row]))
            cards, events = self.replay("knowu", persona)
            self.assertEqual(len(events), 2)
            self.assertEqual([c["anchors"] for c in cards], [["1"]])
            self.assertEqual(cards[0]["source"], "BatterySaverRoutineTask")
            self.assertIn("power_saving_mode", cards[0]["candidates"][0])
            self.assertIn("17%", events[0]["payload"]["activity"]["scene"])
            self.assertNotIn("history", events[1]["payload"]["activity"])
            self.assertNotIn("label", json.dumps(events))
            cards, events = self.replay("knowu", persona, day="day-1", start_window=2)
            self.assertEqual(cards, [])
            self.assertEqual(len(events[0]["payload"]["activity"]["history"]), 2)
        battery.write_text(battery.read_text().replace("custom_battery", "absent"))
        self.assertEqual(self.replay("knowu", "user")[0], [])

    def test_knowu_requires_routine_sources(self):
        logs = self.root / "user_logs"
        logs.mkdir()
        (logs / "user.json").write_text("[]")
        (self.root / "user_profile").mkdir()
        (self.root / "user_profile/user.yaml").write_text("user_profile: {habits: {}}")
        with self.assertRaisesRegex(ValueError, "No KnowU routine definitions"):
            prepare(logs / "user", dataset="knowu")
