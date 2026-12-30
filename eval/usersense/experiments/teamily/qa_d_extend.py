"""Compare focused QA D variants with the original training scores."""

from concurrent.futures import ThreadPoolExecutor
import argparse
import os
from pathlib import Path
from dotenv import dotenv_values
from qa_d_focus import MODES
from qa_d_run import NAME, HERE
from replay import read, save, sha, split_all, trial, verify


def run(root, out):
    plan = read(root / "plan.json")
    parent = read(root / "frozen.json")
    if parent["plan_hash"] != sha(root / "plan.json"):
        raise ValueError("Changed training plan")
    config = plan["config"]
    train, test = split_all(Path(config["data"]), config["cutoff_ns"], config["judge"])[
        0
    ][NAME]
    if (len(train[1]), len(test[1])) != (93, 94):
        raise ValueError("Check chronological split")
    paths = [
        HERE / x
        for x in [
            "qa_d_focus.py",
            "qa_d_extend.py",
            "qa_d_run.py",
            "reward_agent.py",
            "meta_agent.py",
            "meta_policy.py",
        ]
    ]
    for x in plan["hashes"]:
        paths.append(
            HERE.parents[1] / "examples" / x
            if x == "sqlite_observer.py"
            else HERE.parents[1] / "src/usersense" / x
            if x == "inference.py"
            else HERE / x
        )
    hashes = {p.name: sha(p) for p in paths}
    if any(hashes[k] != h for k, h in plan["hashes"].items()):
        raise ValueError("Changed parent source")
    lock = dict(
        parent=sha(root / "frozen.json"),
        config=config,
        modes=list(MODES),
        hashes=hashes,
    )
    out.mkdir(parents=True, exist_ok=True)
    if (out / "plan.json").exists() and read(out / "plan.json") != lock:
        raise ValueError("Changed candidates")
    save(out / "plan.json", lock)

    def fit(mode):
        return trial(out / "train" / mode, train, [HERE / "qa_d_focus.py", mode], 3)

    with ThreadPoolExecutor(len(MODES)) as pool:
        results = parent["training"] | dict(
            zip(MODES, pool.map(fit, MODES), strict=True)
        )
    for score in results.values():
        if verify(Path(score["folder"]), train[0]) != score:
            raise ValueError("Invalid replay")
    best = max(
        results,
        key=lambda m: (
            results[m]["reward"],
            results[m]["accepted"],
            -results[m]["offers"],
        ),
    )
    frozen = dict(winner=best, training=results, plan_hash=sha(out / "plan.json"))
    if (out / "frozen.json").exists() and read(out / "frozen.json") != frozen:
        raise ValueError("Changed frozen selection")
    save(out / "frozen.json", frozen)
    print("Frozen", best, flush=True)
    if any(hashes[p.name] != sha(p) for p in paths):
        raise ValueError("Source changed")
    if best in MODES:
        score = trial(out / "test" / best, test, [HERE / "qa_d_focus.py", best], 3)
    else:
        score = read(root / "results.json")["test"]
    if verify(Path(score["folder"]), test[0]) != score:
        raise ValueError("Test ledger mismatch")
    save(out / "results.json", dict(**frozen, test=score))
    print(score)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--env-file", type=Path, default=HERE.parents[3] / ".env")
    args = parser.parse_args()
    config = read(args.root / "plan.json")["config"]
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
    run(args.root.resolve(), args.output.resolve())
