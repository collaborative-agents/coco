"""Evaluate two evidence filters against an existing tracker search."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import time
from dotenv import dotenv_values
from ledger_evidence import MODES
from ledger_run import HERE, NAME
from replay import read, save, sha, split_all, trial, verify


def extend(root, env_file):
    plan = read(root / "plan.json")
    config = plan["config"]
    key = os.environ.pop("NV_INFERENCE_API_KEY", None) or dotenv_values(env_file).get(
        "NV_INFERENCE_API_KEY"
    )
    if not key:
        raise ValueError("Set NV_INFERENCE_API_KEY")
    os.environ.update(
        OBSERVER_MODEL=config["model"],
        HOSTED_VLLM_API_BASE=config["judge"]["endpoint"],
        HOSTED_VLLM_API_KEY=key,
        USERSENSE_TASK_JUDGE_API_KEY=key,
    )
    train, test = split_all(Path(config["data"]), config["cutoff_ns"], config["judge"])[
        0
    ][NAME]
    out = root / "evidence"
    out.mkdir(exist_ok=True)
    agent = HERE / "ledger_evidence.py"
    lock = dict(
        agent=sha(agent),
        script=sha(Path(__file__)),
        parent=sha(root / "plan.json"),
        modes=list(MODES),
    )
    if (out / "plan.json").exists() and read(out / "plan.json") != lock:
        raise ValueError("Experiment changed")
    save(out / "plan.json", lock)

    def fit(mode):
        return trial(
            out / "train" / mode, train, [agent, mode, root / "train-cache"], 3
        )

    with ThreadPoolExecutor(2) as pool:
        extra = dict(zip(MODES, pool.map(fit, MODES), strict=True))
    for _ in range(720):
        if (root / "frozen.json").exists():
            break
        time.sleep(5)
    parent = read(root / "frozen.json")
    results = parent["training"] | extra
    for score in results.values():
        if verify(Path(score["folder"]), train[0]) != score:
            raise ValueError("Bad training ledger")
    winner = max(
        results,
        key=lambda m: (
            results[m]["reward"],
            results[m]["accepted"],
            -results[m]["offers"],
        ),
    )
    selection = dict(winner=winner, training=results, lock=lock)
    if (out / "frozen.json").exists() and read(out / "frozen.json") != selection:
        raise ValueError("Changed selection")
    save(out / "frozen.json", selection)
    print("Frozen", winner, flush=True)
    if winner in MODES:
        if sha(agent) != lock["agent"]:
            raise ValueError("Policy changed")
        score = trial(
            out / "test" / winner, test, [agent, winner, out / "test-cache"], 3
        )
    else:
        for _ in range(720):
            if (root / "results.json").exists():
                break
            time.sleep(5)
        score = read(root / "results.json")["test"]
    if score != verify(Path(score["folder"]), test[0]):
        raise ValueError("Bad test ledger")
    save(out / "results.json", dict(**selection, test=score))
    print(score)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--env-file", type=Path, default=HERE.parents[3] / ".env")
    args = parser.parse_args()
    extend(args.root.resolve(), args.env_file)
