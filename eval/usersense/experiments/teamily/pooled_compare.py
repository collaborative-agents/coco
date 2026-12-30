"""Compare specialist-plus-pooled policies on training, then score the selected policy."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from example_run import lock
from general_run import SUBJECTS
from pooled_fit import HERE, configure
from pooled_refine import wait
from replay import sha, trial, verify


def main():
    _, pairs, root, _, _ = configure()
    personal = root / "personal"
    out = root / "hybrid"
    out.mkdir(exist_ok=True)
    agent = HERE / "pooled_hybrid.py"
    targets = list(SUBJECTS.values())
    files = [
        agent,
        Path(__file__),
        *HERE.glob("pooled_*.py"),
        *[personal / n / "essential.json" for n in targets],
    ]
    for name in SUBJECTS:
        files.extend(HERE.glob(f"{name}_*.py"))
    hashes = {str(p): sha(p) for p in files}
    lock(out / "plan.json", dict(hashes=hashes, parent=sha(personal / "plan.json")))

    def evaluate(n, split):
        policy = personal / n / "essential.json"
        cmd = [agent, n[5:], policy, root / "cache"]
        pair = pairs[n][split]
        score = trial(out / n / ("test" if split else "train"), pair, cmd, 2)
        if verify(Path(score["folder"]), pair[0]) != score:
            raise ValueError("Ledger mismatch")
        print(n, split, score["reward"], score["accepted"], score["offers"], flush=True)
        return score

    with ThreadPoolExecutor(3) as pool:
        scores = dict(
            zip(targets, pool.map(lambda n: evaluate(n, 0), targets), strict=True)
        )
    parent = wait(personal / "frozen.json")
    selected = {}
    for n in targets:
        candidates = parent[n]["training"] | {"hybrid": scores[n]}
        winner = max(
            candidates,
            key=lambda k: (
                candidates[k]["reward"],
                candidates[k]["accepted"],
                -candidates[k]["offers"],
            ),
        )
        source = (
            personal / n / "essential.json"
            if winner == "hybrid"
            else Path(parent[n]["policy"])
        )
        selected[n] = dict(
            training=candidates, winner=winner, policy=str(source), digest=sha(source)
        )
    lock(out / "frozen.json", selected)
    print("Frozen", {n: r["winner"] for n, r in selected.items()}, flush=True)
    trials = wait(personal / "results.json")["test"]
    if any(sha(p) != hashes[str(p)] for p in files):
        raise ValueError("Source changed")
    fresh = [n for n in targets if selected[n]["winner"] == "hybrid"]
    with ThreadPoolExecutor(3) as pool:
        trials.update(
            zip(fresh, pool.map(lambda n: evaluate(n, 1), fresh), strict=True)
        )
    lock(out / "results.json", dict(frozen=selected, test=trials))


if __name__ == "__main__":
    main()
