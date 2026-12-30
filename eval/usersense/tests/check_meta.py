import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments/teamily"))
import meta
import meta_policy


def case(person, positive):
    windows = []
    for i in range(12):
        author = person if i % 2 == 0 else "peer"
        windows.append(
            dict(
                event=dict(id=f"a/{i}"),
                observation=dict(
                    supported_person=person, events=[dict(payload=dict(author=author))]
                ),
            )
        )
    cards = [
        dict(anchors=[str(i)], issue=person, candidates=[], rubric={}) for i in positive
    ]
    return dict(
        supported_person=person, windows=windows, days={"one": dict(cards=cards)}
    )


class MetaTests(unittest.TestCase):
    def test_independent_adaptation(self):
        a, b = case("Alice", [0, 2, 4, 6, 8]), case("Bob", [1, 3, 5, 7])
        recipe = meta.meta_fit([meta.rows(a), meta.rows(b)])
        with patch.object(
            meta,
            "synthesize",
            side_effect=lambda config, name, examples: [x["need"] for x in examples],
        ):
            pa = meta.learn(recipe, a, {})
            pb = meta.learn(recipe, b, {})
        self.assertEqual(pa["guide"], ["Alice"] * 5)
        self.assertEqual(pb["guide"], ["Bob"] * 4)
        self.assertTrue(meta.route(pa["gate"], a["windows"][0]["observation"]))
        self.assertFalse(meta.route(pb["gate"], b["windows"][0]["observation"]))

    def test_forward_only(self):
        data = meta.rows(case("Alice", [1, 3, 5, 7]))
        with patch.object(meta_policy, "adapt", wraps=meta_policy.adapt) as spy:
            meta_policy.loss(dict(fields=["own"], strength=1), data)
        self.assertEqual(
            [call.args[1] for call in spy.call_args_list], [data[:4], data[:8]]
        )

    def test_no_examples(self):
        history = case("Alice", [])
        policy = meta.learn(dict(fields=["own"], strength=1), history, {})
        self.assertFalse(
            meta.route(policy["gate"], history["windows"][1]["observation"])
        )

    def test_mixed_personas(self):
        data = case("Alice", [2])
        data["windows"][0]["observation"]["supported_person"] = "Bob"
        with self.assertRaisesRegex(ValueError, "mixes"):
            meta.rows(data)
