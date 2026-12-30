"""Select a dedicated Manager A policy on the first half, then score the second."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from dotenv import dotenv_values

from manager_policy import CANDIDATES as MODES, BUDGET
from replay import read, save, sha, split_all, trial

HERE = Path(__file__).resolve().parent
NAME = "ep02_manager_a"


def run(config, out):
    pairs, info = split_all(Path(config["data"]), config["cutoff_ns"], config["judge"])
    train, test = pairs[NAME]
    if len(train[1]) != (len(train[1]) + len(test[1])) // 2:
        raise ValueError("Expected chronological half split")
    out.mkdir(parents=True, exist_ok=True)
    files = [
        HERE / f
        for f in (
            "manager_run.py",
            "manager_policy.py",
            "manager_refined.py",
            "manager_agent.py",
            "agent.py",
            "policy.py",
            "meta_agent.py",
            "meta_policy.py",
            "reward_agent.py",
            "replay.py",
        )
    ] + [
        HERE.parents[1] / "examples/sqlite_observer.py",
        HERE.parents[1] / "src/usersense/inference.py",
    ]
    plan = dict(
        config=config,
        split=info["subjects"][NAME],
        hashes={p.name: sha(p) for p in files},
        modes=list(MODES),
        budget=BUDGET,
    )
    if (out / "plan.json").exists() and read(out / "plan.json") != plan:
        raise ValueError("Changed run, use a new directory")
    save(out / "plan.json", plan)

    def evaluate(mode):
        return trial(out / "train" / mode, train, [HERE / "manager_policy.py", mode], 3)

    with ThreadPoolExecutor(len(MODES)) as pool:
        results = dict(zip(MODES, pool.map(evaluate, MODES), strict=True))
    winner = max(
        results,
        key=lambda m: (
            results[m]["reward"],
            results[m]["accepted"],
            -results[m]["offers"],
        ),
    )
    selection = dict(winner=winner, training=results, plan_hash=sha(out / "plan.json"))
    if (out / "frozen.json").exists() and read(out / "frozen.json") != selection:
        raise ValueError("Selection changed")
    save(out / "frozen.json", selection)
    print("Frozen", winner, flush=True)
    if any(sha(p) != plan["hashes"][p.name] for p in files):
        raise ValueError("Code changed during training")
    score = trial(out / "test" / winner, test, [HERE / "manager_policy.py", winner], 3)
    save(out / "results.json", dict(**selection, test=score))
    print(score, flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--env-file", type=Path, default=HERE.parents[3] / ".env")
    args = parser.parse_args()
    config = read(args.config)
    key = os.environ.pop("NV_INFERENCE_API_KEY", None) or dotenv_values(
        args.env_file
    ).get("NV_INFERENCE_API_KEY")
    if not key:
        parser.error("Set NV_INFERENCE_API_KEY")
    os.environ.update(
        OBSERVER_MODEL=config["model"],
        HOSTED_VLLM_API_BASE=config["judge"]["endpoint"],
        HOSTED_VLLM_API_KEY=key,
        USERSENSE_TASK_JUDGE_API_KEY=key,
    )
    run(config, args.output.resolve())
