"""Exercise calendar isolation and feature scoring for the auxiliary gate."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))

from pooled_gate import features, fit, value
from pooled_validate import folds, threshold


class TimingTest(unittest.TestCase):
    def test_exclude_same_day_cross_person(self):
        samples = [
            ("a", "qa", "one", {"x": 1}, True),
            ("a", "ops", "two", {"x": 1}, True),
            ("b", "qa", "three", {"x": 1}, False),
        ]
        result = folds(samples)
        self.assertEqual(result["one"], result["two"])
        self.assertLess(result["one"], 0)
        self.assertGreater(result["three"], 0)

    def test_fit_and_cutoff(self):
        data = [({"signal": 1}, True), ({"other": 1}, False)]
        weights = fit(data)
        self.assertGreater(value(weights, data[0][0]), 0)
        self.assertEqual(threshold({"a": True, "b": False}, {"a": 3, "b": 1}), 3)
        self.assertGreater(threshold({"a": False}, {"a": 1}), 1)

    def test_different_roles(self):
        p = {"current": [["today", "group", "A", "Check billing", None, ["B"]]]}
        self.assertIn("own", features(p, "A"))
        self.assertIn("mentioned", features(p, "B"))
        self.assertNotIn("own", features(p, "B"))
