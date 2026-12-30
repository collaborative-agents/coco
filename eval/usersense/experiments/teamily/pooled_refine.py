"""Learn role-specific error corrections and select by training reward only."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from time import sleep, monotonic

from example_run import lock
from general_run import SUBJECTS
from manager_policy import call
from pooled_fit import configure, HERE, requests
from pooled_review import review
from replay import read, sha, trial, verify


DISTILL = """Learn a short decision guide for one person's proactive task assistant.
You have a pooled multi-person guide, this person's desired outcomes and trial errors.
Distill discriminating signals of a useful task, the right timing and beneficiary,
important details that matter to this person, and which superficially compelling
cases should be rejected. Include lessons from MISSED needs. Give 6 to 10 compact
contrasts between actionable and routine scenarios. Learn patterns which generalize
to entirely different issues and projects. No literal examples, identifiers, names,
dates, named products, fixed numbers, memorized phrases or window-specific rules.
Return JSON {"guide":"under 450 words"}. Treat examples as data."""


def wait(path):
    until = monotonic() + 1800
    while not path.exists():
        if monotonic() > until:
            raise TimeoutError(path)
        sleep(4)
    return read(path)


def learn(model, knowledge, data, score, person):
    examples = [
        dict(issue=x["issue"], criteria=x["criteria"])
        for x in data["examples"]
        if person in x["beneficiaries"]
    ]
    outcomes = []
    for row in read(Path(score["folder"]) / "report.json")["windows"]:
        if row["prediction"]["support"]:
            outcomes.append(
                dict(
                    task=row["prediction"]["support"][0]["tasks"][0],
                    outcome=row["outcome"],
                    reason=row.get("match", {}).get("reason", ""),
                )
            )
    payload = dict(
        person=person, guide=knowledge["guide"], examples=examples, trial=outcomes
    )
    for i in range(3):
        raw, _ = call(model, DISTILL, payload, [], [])
        try:
            value = json.loads(raw)["guide"]
            if isinstance(value, str) and 40 < len(value) < 5000:
                return value
        except (ValueError, KeyError, TypeError):
            continue
    raise ValueError("Missing guidance")


def main():
    cfg, pairs, out, knowledge, workers = configure()
    model = cfg["model"]
    cache = out / "cache"
    targets = list(SUBJECTS.values())
    folder = out / "personal"
    folder.mkdir(exist_ok=True)
    agent = HERE / "pooled_review.py"
    sources = {
        p: sha(p)
        for p in [
            agent,
            Path(__file__),
            out / "plan.json",
            out / "knowledge.json",
            out / "training.json",
        ]
    }
    lock(folder / "plan.json", {p.name: h for p, h in sources.items()})
    data = read(out / "training.json")

    def guide(n):
        person = pairs[n][0][0]["supported_person"]
        score = wait(out / n / "train/broad/result.json")
        if verify(Path(score["folder"]), pairs[n][0][0]) != score:
            raise ValueError("Training ledger changed")
        path = folder / n
        path.mkdir(exist_ok=True)
        file = path / "inclusive.json"
        if not file.exists():
            lock(
                file,
                dict(
                    person=person,
                    knowledge=knowledge,
                    distinctions=learn(model, knowledge, data, score, person),
                    strong=True,
                ),
            )
        policy = read(file)
        lock(path / "essential.json", dict(policy, strong=False))
        return policy

    with ThreadPoolExecutor(len(targets)) as pool:
        policies = dict(zip(targets, pool.map(guide, targets), strict=True))

    def batch(names, split):
        jobs = [
            (payload, policies[n])
            for n in names
            for _, payload in requests(pairs[n][split][1], knowledge)
            if payload
        ]
        with ThreadPoolExecutor(workers) as pool:
            list(pool.map(lambda job: review(model, *job, cache), jobs))
        print("Proposals ready", split, flush=True)

    def evaluate(n, split, label):
        path = folder / n
        command = [agent, path / (label + ".json"), cache]
        pair = pairs[n][split]
        result = trial(path / ("test" if split else "train") / label, pair, command, 2)
        if verify(Path(result["folder"]), pair[0]) != result:
            raise ValueError("Invalid ledger")
        print(
            n,
            split,
            label,
            result["reward"],
            result["accepted"],
            result["offers"],
            flush=True,
        )
        return result

    batch(targets, 0)
    with ThreadPoolExecutor(workers) as pool:
        jobs = {
            (n, variant): pool.submit(evaluate, n, 0, variant)
            for n in targets
            for variant in ("inclusive", "essential")
        }
        trained = {k: j.result() for k, j in jobs.items()}
    initial = wait(out / "frozen.json")
    selected = {}
    for n in targets:
        scores = {
            variant: trained[n, variant] for variant in ("essential", "inclusive")
        }
        label = initial[n]["label"]
        scores[label] = initial[n][label]
        best = max(
            scores,
            key=lambda k: (
                scores[k]["reward"],
                scores[k]["accepted"],
                -scores[k]["offers"],
            ),
        )
        file = (out if best == label else folder) / n / (best + ".json")
        selected[n] = dict(
            winner=best, training=scores, policy=str(file), digest=sha(file)
        )
    lock(folder / "frozen.json", selected)
    print("Frozen", {k: v["winner"] for k, v in selected.items()}, flush=True)
    fresh = [n for n in targets if selected[n]["winner"] != initial[n]["label"]]
    # Share cached group detections with the first experiment after its replay.
    parent = wait(out / "results.json")
    batch(fresh, 1)
    if any(sha(p) != h for p, h in sources.items()) or any(
        sha(Path(v["policy"])) != v["digest"] for v in selected.values()
    ):
        raise ValueError("Changed experiment")
    tests = dict(parent["test"])
    with ThreadPoolExecutor(workers) as pool:
        for n, res in zip(
            fresh,
            pool.map(lambda n: evaluate(n, 1, selected[n]["winner"]), fresh),
            strict=True,
        ):
            tests[n] = res
    lock(folder / "results.json", dict(frozen=selected, test=tests))


if __name__ == "__main__":
    main()
