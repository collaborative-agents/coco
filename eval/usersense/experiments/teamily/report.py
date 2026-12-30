"""Regrade the stored experiment locally without inference."""

import argparse
import os
from pathlib import Path
from policy import Rule, matches
from replay import cards, read, save, sha, split_all, verify


def gate_counts(case, stream, rules):
    hits = {
        e["id"].rsplit("/", 1)[1]
        for e in stream
        if matches(e["payload"]["activity"], rules)
    }
    return dict(
        trigger_windows=len(hits),
        windows=len(stream),
        anchored_cards=sum(bool(hits.intersection(c["anchors"])) for c in cards(case)),
        opportunities=len(cards(case)),
    )


def combine(rows):
    totals = {
        k: sum(row[k] for row in rows)
        for k in ("reward", "accepted", "offers", "opportunities", "windows")
    }
    for field, denom in [("coverage", "opportunities"), ("precision", "offers")]:
        totals[field] = totals["accepted"] / totals[denom] if totals[denom] else None
    return totals


def checked(score, case):
    if verify(Path(score["folder"]), case) != score:
        raise ValueError(f"Result mismatch in {score['folder']}")
    return score


def summarize(root, exclude):
    config = read(root / "config.json")
    pairs, info = split_all(Path(config["data"]), config["cutoff_ns"], config["judge"])
    out = root / "learned"
    plan = read(out / "plan.json")
    if plan["config"] != config or plan["split"] != info or exclude not in pairs:
        raise ValueError("Check split, config and excluded persona")
    for filename, digest in plan["source"].items():
        if sha(out / filename) != digest:
            raise ValueError(f"Source snapshot changed: {filename}")
    manifest = read(out / "frozen.json")
    selected = manifest["selection"]
    for name, (train, _) in pairs.items():
        win = selected[name]
        scores = [checked(s, train[0]) for s in win["train_scores"]]
        best = max(
            range(len(scores)),
            key=lambda i: (scores[i]["reward"], -scores[i]["offers"]),
        )
        chosen = out / "training" / name / str(best) / "policy.json"
        if (
            win["round"] != best
            or sha(chosen) != win["sha256"]
            or read(chosen) != win["rules"]
        ):
            raise ValueError(f"Selection differs for {name}")
    data = {}
    for arm in ("baseline", "fixed", "personal", "others", "pooled"):
        learned = arm in ("personal", "others", "pooled")
        directory = (out if learned else root) / arm
        if not directory.exists() and not learned:
            continue
        results = {}
        for name, (_, (case, stream)) in pairs.items():
            score = checked(read(directory / name / "result.json"), case)
            if learned:
                others = [k for k in pairs if k != name]
                sources = {
                    "personal": [name],
                    "others": others,
                    "pooled": [name] + others,
                }[arm]
                path = out / f"{arm}-{name}.json"
                if manifest["policies"][path.name] != dict(
                    sources=sources, sha256=sha(path)
                ) or read(path) != [r for k in sources for r in selected[k]["rules"]]:
                    raise ValueError(f"Invalid policy for {arm} {name}")
                rules = [Rule.model_validate(r) for r in read(path)]
                score.update(gate_counts(case, stream, rules))
                score["train_gate"] = gate_counts(*pairs[name][0], rules)
            results[name] = score
        data[arm] = dict(
            personas=results,
            all=combine(results.values()),
            transfer=combine([v for k, v in results.items() if k != exclude]),
        )
    summary = dict(split=info, excluded=exclude, arms=data)
    save(root / "summary.json", summary)
    lines = [
        "# Teamily transfer",
        "",
        f"Transfer excludes {exclude}. Cells show reward and accepted/offered counts.",
        "",
        "| Persona | " + " | ".join(data) + " |",
        "|---|" + "---:|" * len(data),
    ]
    for name in [*pairs, "all", "transfer"]:
        cells = []
        for group in data.values():
            s = group[name] if name in ("all", "transfer") else group["personas"][name]
            cells.append(f"{s['reward']:+g} ({s['accepted']}/{s['offers']})")
        lines.append("| " + name + " | " + " | ".join(cells) + " |")
    lines.extend(
        [
            "",
            "## Learned rules across splits",
            "",
            "Each cell shows triggered windows and opportunities with a trigger on an anchor window.",
            "",
            "| Persona | Training rewards | Selected round (1-based) | Personal train | Personal test | Others test | Pooled test |",
            "|---|---|---:|---|---|---|---|",
        ]
    )
    for name, s in selected.items():
        rewards = ", ".join(f"{r['reward']:+g}" for r in s["train_scores"])
        cells = []
        for row in [
            data["personal"]["personas"][name]["train_gate"],
            *(data[arm]["personas"][name] for arm in ("personal", "others", "pooled")),
        ]:
            cells.append(
                f"{row['trigger_windows']}/{row['windows']} and {row['anchored_cards']}/{row['opportunities']}"
            )
        lines.append(
            f"| {name} | {rewards} | {s['round'] + 1} | " + " | ".join(cells) + " |"
        )
    lines.extend(
        [
            "",
            f"Shared test needs account for {info['distinct'][1]['opportunities']} distinct IDs. Personas share conversations and results are correlated. Engineer E was used in earlier policy development. Silence earns zero.",
        ]
    )
    text = "\n".join(lines) + "\n"
    (root / "summary.md").write_text(text)
    print(text)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--exclude", default="ep01_engineer_e")
    args = parser.parse_args()
    summarize(args.root, args.exclude)
