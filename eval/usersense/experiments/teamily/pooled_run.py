"""Calibrate personal interruption thresholds on first-half graded offers."""

from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
from pathlib import Path
from time import sleep, monotonic

from example_run import lock
from general_run import SUBJECTS
from pooled_agent import Detection, choose, key, ranked
from pooled_fit import configure, HERE, requests, warm
from replay import read, sha, trial, verify

BASE = dict(confidence=3, fit=3, total=6)


def calibrate(rows):
    # Score only proposals judged during the permissive replay. The winning
    # threshold is re-run from scratch to account for changing credit.
    candidates = []
    for c, f, t in product(range(3, 6), range(3, 6), range(6, 11)):
        if t < c + f or t > min(c, f) + 5:
            continue
        kept = [
            reward
            for conf, fit, reward in rows
            if conf >= c and fit >= f and conf + fit >= t
        ]
        if kept:
            candidates.append(
                (
                    (sum(kept), kept.count(1), t, f, c),
                    dict(confidence=c, fit=f, total=t),
                )
            )
    return max(candidates, key=lambda pair: pair[0])[1] if candidates else BASE


def graded_scores(stream, knowledge, score, person, model, cache):
    rows = []
    ledger = Path(score["folder"]) / "decisions.jsonl"
    for line, (tid, payload) in zip(
        ledger.read_text().splitlines(), requests(stream, knowledge), strict=True
    ):
        row = json.loads(line)
        if row["trigger_id"] != tid:
            raise ValueError("Out-of-order replay")
        support = row["prediction"]["support"]
        if not support:
            continue
        proposal = Detection.model_validate(
            read(cache / (key(model, payload) + ".json"))
        )
        task = support[0]["tasks"][0]
        if choose(proposal, person, BASE) != task:
            raise ValueError("Cached draft differs from live replay")
        c, f, _ = next(r for r in ranked(proposal, person) if r[2] == task)
        rows.append((c, f, row["reward"]))
    return rows


def run():
    cfg, pairs, out, knowledge, workers = configure()
    model = cfg["model"]
    cache = out / "cache"
    agent = HERE / "pooled_agent.py"
    targets = list(SUBJECTS.values())
    expected = {
        key(model, p)
        for train, _ in pairs.values()
        for _, p in requests(train[1], knowledge)
        if p
    }
    limit = monotonic() + 1500
    while any(not (cache / (k + ".json")).is_file() for k in expected):
        if monotonic() > limit:
            raise TimeoutError("Incomplete proposal cache. Resume pooled_fit.py first.")
        sleep(4)
    lock(
        out / "calibration.json",
        dict(
            runner=sha(Path(__file__)),
            plan=sha(out / "plan.json"),
            guide=sha(out / "knowledge.json"),
            threshold=BASE,
        ),
    )

    def evaluate(name, split, label, rule):
        pair = pairs[name][split]
        path = out / name
        path.mkdir(exist_ok=True)
        file = path / (label + ".json")
        lock(
            file,
            dict(person=pair[0]["supported_person"], rule=rule, knowledge=knowledge),
        )
        result = trial(
            path / ("test" if split else "train") / label, pair, [agent, file, cache], 2
        )
        if verify(Path(result["folder"]), pair[0]) != result:
            raise ValueError("Invalid replay")
        print(
            name,
            split,
            label,
            rule,
            result["reward"],
            result["accepted"],
            result["offers"],
            flush=True,
        )
        return result

    def fit(name):
        case, stream = pairs[name][0]
        broad = evaluate(name, 0, "broad", BASE)
        rows = graded_scores(
            stream, knowledge, broad, case["supported_person"], model, cache
        )
        rule = calibrate(rows)
        adjusted = evaluate(name, 0, "adjusted", rule) if rule != BASE else broad
        label = (
            "adjusted"
            if (adjusted["reward"], adjusted["accepted"], -adjusted["offers"])
            >= (broad["reward"], broad["accepted"], -broad["offers"])
            and rule != BASE
            else "broad"
        )
        winner = rule if label == "adjusted" else BASE
        return dict(
            label=label,
            rule=winner,
            broad=broad,
            adjusted=adjusted,
            training_scores=rows,
            policy_hash=sha(out / name / (label + ".json")),
        )

    with ThreadPoolExecutor(len(targets)) as pool:
        frozen = dict(zip(targets, pool.map(fit, targets), strict=True))
    lock(out / "frozen.json", frozen)
    print("Training frozen", flush=True)
    warm(model, [pairs[n][1][1] for n in targets], knowledge, cache, workers)

    def test(name):
        selected = frozen[name]
        if sha(out / name / (selected["label"] + ".json")) != selected["policy_hash"]:
            raise ValueError("Policy changed")
        return evaluate(name, 1, selected["label"], selected["rule"])

    with ThreadPoolExecutor(len(targets)) as pool:
        tests = dict(zip(targets, pool.map(test, targets), strict=True))
    lock(out / "results.json", dict(frozen=frozen, test=tests))


if __name__ == "__main__":
    run()
