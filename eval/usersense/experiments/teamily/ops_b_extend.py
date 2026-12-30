"""Compare two additional Ops B training candidates with the original search."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path

from dotenv import dotenv_values
from ops_b_extended import EXTENDED
from ops_b_run import HERE, NAME
from replay import read, save, sha, split_all, trial, verify


def run(root, env_file):
    parent = read(root / "plan.json")
    selection = read(root / "frozen.json")
    if selection["plan_hash"] != sha(root / "plan.json"):
        raise ValueError("Original freeze changed")
    config = parent["config"]
    train, test = split_all(Path(config["data"]), config["cutoff_ns"], config["judge"])[
        0
    ][NAME]
    if (len(train[1]), len(test[1])) != (75, 76):
        raise ValueError("Unexpected chronological split")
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
    out = root / "extended"
    out.mkdir(exist_ok=True)
    agent = HERE / "ops_b_extended.py"
    plan = dict(
        parent=sha(root / "frozen.json"),
        agent=sha(agent),
        script=sha(Path(__file__)),
        modes=list(EXTENDED),
    )
    if (out / "plan.json").exists() and read(out / "plan.json") != plan:
        raise ValueError("Use a fresh experiment")
    save(out / "plan.json", plan)

    def fit(mode):
        return trial(out / "train" / mode, train, [agent, mode], 3)

    with ThreadPoolExecutor(len(EXTENDED)) as pool:
        results = selection["training"] | dict(
            zip(EXTENDED, pool.map(fit, EXTENDED), strict=True)
        )
    for row in results.values():
        if row != verify(Path(row["folder"]), train[0]):
            raise ValueError("Changed training ledger")
    winner = max(
        results,
        key=lambda m: (
            results[m]["reward"],
            results[m]["accepted"],
            -results[m]["offers"],
        ),
    )
    frozen = dict(winner=winner, training=results, plan_hash=sha(out / "plan.json"))
    if (out / "frozen.json").exists() and read(out / "frozen.json") != frozen:
        raise ValueError("Changed selection")
    save(out / "frozen.json", frozen)
    print("Frozen", winner, flush=True)
    if winner == selection["winner"]:
        score = read(root / "results.json")["test"]
    elif winner in EXTENDED and sha(agent) == plan["agent"]:
        score = trial(out / "test" / winner, test, [agent, winner], 3)
    else:
        raise ValueError("Inconsistent candidate")
    if score != verify(Path(score["folder"]), test[0]):
        raise ValueError("Changed test ledger")
    save(out / "results.json", dict(**frozen, test=score))
    print(score)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--env-file", type=Path, default=HERE.parents[3] / ".env")
    args = parser.parse_args()
    run(args.root.resolve(), args.env_file)
