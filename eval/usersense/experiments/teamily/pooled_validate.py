"""Choose personal interruption cutoffs with shared calendar-day folds."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from example_run import lock
from general_run import SUBJECTS
from pooled_fit import HERE, configure, requests
from pooled_gate import fit, features, value
from replay import cards, read, sha, trial, verify


def records(pairs, knowledge):
    samples = []
    for n, (first, _) in pairs.items():
        case, stream = first
        anchors = {w for card in cards(case) for w in card["anchors"]}
        for tid, payload in requests(stream, knowledge):
            if payload:
                date = payload["current"][0][0][:10]
                x = features(payload, case["supported_person"])
                samples.append((date, n, tid, x, tid.split("/")[-1] in anchors))
    return samples


def folds(samples):
    scores = {}
    for day in sorted({r[0] for r in samples}):
        model = fit([(x, y) for date, _, _, x, y in samples if date != day])
        for date, n, tid, x, y in samples:
            if date == day:
                scores[tid] = value(model, x)
    return scores


def threshold(outcomes, scores):
    """Maximize F0.5 for opportunity anchors, prioritizing precision."""
    positives = sum(outcomes.values())
    if not positives:
        return 100.0
    candidates = []
    for cutoff in sorted({scores[k] for k in outcomes}):
        kept = [v for k, v in outcomes.items() if scores[k] >= cutoff]
        candidates.append((1.25 * sum(kept) / (0.25 * positives + len(kept)), cutoff))
    return max(candidates)[-1]


def main():
    cfg, pairs, root, knowledge, workers = configure()
    out = root / "validation"
    out.mkdir(exist_ok=True)
    agent = HERE / "pooled_gate.py"

    samples = records(pairs, knowledge)
    validation = folds(samples)
    weights = fit([(x, y) for _, _, _, x, y in samples])
    lock(
        out / "plan.json",
        dict(
            code=sha(agent),
            runner=sha(Path(__file__)),
            source=sha(root / "personal/frozen.json"),
            validation=validation,
        ),
    )
    targets = list(SUBJECTS.values())
    files = {}
    for n in targets:
        outcomes = {tid: y for _, subject, tid, _, y in samples if subject == n}
        cutoff = threshold(outcomes, validation)
        path = out / n
        path.mkdir(exist_ok=True)
        files[n] = path / "policy.json"
        policy = read(root / "personal" / n / "inclusive.json")
        lock(files[n], dict(policy, weights=weights, threshold=cutoff))
        print(n, "cutoff", cutoff, "training windows", len(outcomes), flush=True)
    lock(out / "frozen.json", {n: sha(p) for n, p in files.items()})

    def evaluate(n, split):
        pair = pairs[n][split]
        score = trial(
            out / n / ("test" if split else "train"),
            pair,
            [agent, files[n], root / "cache"],
            2,
        )
        if score != verify(Path(score["folder"]), pair[0]):
            raise ValueError("Invalid trial")
        print(n, split, score["reward"], score["accepted"], score["offers"], flush=True)
        return score

    with ThreadPoolExecutor(workers) as pool:
        results = {
            label: dict(
                zip(
                    targets,
                    pool.map(lambda n: evaluate(n, split), targets),
                    strict=True,
                )
            )
            for split, label in enumerate(("train", "test"))
        }
    lock(out / "results.json", results)


if __name__ == "__main__":
    main()
