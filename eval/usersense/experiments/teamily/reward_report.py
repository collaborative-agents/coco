"""Verify reward selection and compare paired results without inference."""

import argparse
import os
from pathlib import Path

from replay import read, sha, split_all, subset, verify
from reward_fit import select


def check(score, case):
    actual = verify(Path(score["folder"]), case)
    if not actual or any(score[k] != v for k, v in actual.items()):
        raise ValueError("Score mismatch")
    return actual


def report(root, previous=None):
    plan = read(root / "plan.json")
    config = plan["config"]
    data = Path(config["data"])
    names = plan["people"]
    full, info = split_all(data, config["cutoff_ns"], config["judge"])
    early, _ = split_all(data, plan["boundary"], config["judge"])
    if plan["split"] != info:
        raise ValueError("Split mismatch")
    selection = read(root / "selection.json")
    scores = selection["scores"]
    first = read(root / "search/scores.json")
    revised = read(root / "revision/scores.json")
    if (
        scores != first | revised
        or select(first) != selection["parent"]
        or select(scores) != selection["winner"]
    ):
        raise ValueError("Selection mismatch")
    winner = selection["recipes"][selection["winner"]]
    if winner != read(root / "recipe.json"):
        raise ValueError("Recipe mismatch")
    final = read(root / "results.json")
    earlier = read(previous / "results.json") if previous else None
    for n in names:
        t, s = full[n][0]
        val, _ = subset(t, s, range(len(early[n][0][1]), len(s)))
        test = full[n][1][0]
        for v, results in (scores | {"personal": final}).items():
            phase = (
                "final"
                if v == "personal"
                else ("revision" if v == "revised" else "search")
            )
            folder = root / phase
            p = folder / v / (n + ".json")
            if read(folder / "frozen.json")[v + "/" + n] != sha(p):
                raise ValueError("Changed policy")
            policy = read(p)
            recipe = winner if phase == "final" else selection["recipes"][v]
            if policy["person"] != test["supported_person"] or (
                "generator" in recipe and policy["recipe"] != recipe
            ):
                raise ValueError("Unexpected policy")
            check(results[n], test if phase == "final" else val)
        if earlier:
            check(earlier[n], test)
    lines = [
        "# Personal policy optimization",
        "",
        "Each row shows total reward per person and accepted offers across the cohort.",
        "",
    ]

    def table(title, groups):
        lines.extend(
            [
                f"## {title}",
                "",
                "| Learner | " + " | ".join(names) + " | Total | Accepted / offered |",
                "|---|" + "---:|" * (len(names) + 2),
            ]
        )
        for label, group in groups.items():
            rows = [group[n] for n in names]
            rewards = [r["reward"] for r in rows]
            cells = [f"{v:+g}" for v in rewards + [sum(rewards)]]
            lines.append(
                "| "
                + label
                + " | "
                + " | ".join(cells)
                + f" | {sum(r['accepted'] for r in rows)}/{sum(r['offers'] for r in rows)} |"
            )
        lines.append("")

    table("Development reward", scores)
    lines.extend(
        [
            f"The feedback revision used {selection['parent']}. The selected learner was {selection['winner']}.",
            "",
        ]
    )
    groups = {"previous": earlier} if earlier else {}
    table("Second-half replay", groups | {"selected": final})
    lines.append(
        "Development windows supplied both feedback and selection scores. Second halves were evaluated previously. Personas share conversations."
    )
    text = "\n".join(lines) + "\n"
    (root / "comparison.md").write_text(text)
    print(text)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    report(args.root, args.previous)
