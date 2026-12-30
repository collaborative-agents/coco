import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))

import qa_d_run
from qa_d_agent import MODES, USER, routes
from replay import read


def message(text, author=USER, channel="team", kind="human"):
    return dict(
        payload=dict(text=text, channel_id=channel, author=author, author_kind=kind)
    )


def activity(*events):
    return dict(supported_person=USER, events=events)


class QADTests(unittest.TestCase):
    def test_identity(self):
        with self.assertRaises(ValueError):
            routes(dict(supported_person="QA C", events=[]), [], "strict")

    def test_channel_history(self):
        window = activity(message("之前的 bug 还是无法使用", author="Ops"))
        self.assertFalse(routes(window, [[0, "other", "Owner", "已经修复"]], "strict"))
        self.assertTrue(routes(window, [[0, "team", "Owner", "已经修复"]], "strict"))

    def test_directed_alerting(self):
        window = activity(message("@QA D 加监控，超过阈值就报警", author="Manager"))
        for mode in MODES:
            hits = routes(window, [], mode)
            self.assertTrue(any("threshold" in hint for _, hint in hits))
        unrelated = activity(message("@QA C 加监控，超过阈值就报警", author="Manager"))
        self.assertFalse(routes(unrelated, [], "strict"))

    def test_automation(self):
        for mode in MODES:
            self.assertFalse(
                routes(
                    activity(message("@QA D 加监控，超过阈值就报警", kind="bot")),
                    [],
                    mode,
                )
            )

    def test_training_only_selection(self):
        train = ({}, [1, 2])
        test = ({}, [3, 4, 5])
        scores = dict(strict=(2, 2, 2), operational=(2, 3, 4), extended=(-1, 0, 1))
        config = dict(data="ignored", cutoff_ns=10, judge={})
        with TemporaryDirectory() as temp:
            root = Path(temp)

            def fake_trial(folder, pair, cmd, retries):
                mode = cmd[1]
                if pair is test:
                    self.assertEqual(read(root / "frozen.json")["winner"], mode)
                    self.assertEqual(mode, "operational")
                    return dict(reward=-5)
                self.assertIs(pair, train)
                reward, accepted, offers = scores[mode]
                return dict(reward=reward, accepted=accepted, offers=offers)

            with (
                patch.object(
                    qa_d_run,
                    "split_all",
                    return_value=(
                        {qa_d_run.NAME: (train, test)},
                        dict(subjects={qa_d_run.NAME: []}),
                    ),
                ),
                patch.object(qa_d_run, "trial", side_effect=fake_trial) as trial,
            ):
                qa_d_run.run(config, root)
                self.assertEqual(trial.call_count, len(MODES) + 1)
                self.assertEqual(read(root / "results.json")["winner"], "operational")
