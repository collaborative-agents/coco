"""Select among original and focused QA C agents using first-half rewards only."""

import argparse
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from dotenv import dotenv_values

from qa_c_focus import MODES
from qa_c_run import HERE, NAME
from replay import read, save, sha, split_all, trial, verify


def extend(base, out):
    plan = read(base / "plan.json")
    past = read(base / "frozen.json")
    if sha(base / "plan.json") != past["plan_hash"]:
        raise ValueError("Prior plan changed")
    config = plan["config"]
    train, test = split_all(Path(config["data"]), config["cutoff_ns"], config["judge"])[
        0
    ][NAME]
    agent = HERE / "qa_c_focus.py"
    files = [agent, Path(__file__), HERE / "qa_c_agent.py", HERE / "qa_c_run.py"]
    for p in files[2:]:
        if sha(p) != plan["hashes"][p.name]:
            raise ValueError("Prior code changed")
    lock = dict(
        prior=sha(base / "frozen.json"),
        hashes={f.name: sha(f) for f in files},
        modes=list(MODES),
    )
    out.mkdir(parents=True, exist_ok=True)
    if (out / "plan.json").exists() and read(out / "plan.json") != lock:
        raise ValueError("Run inputs changed")
    save(out / "plan.json", lock)
    for f in files:
        (out / f.name).write_bytes(f.read_bytes())

    def fit(mode):
        return trial(out / "train" / mode, train, [agent, mode], 3)

    with ThreadPoolExecutor(len(MODES)) as pool:
        scores = past["training"] | dict(zip(MODES, pool.map(fit, MODES), strict=True))
    for score in scores.values():
        if verify(Path(score["folder"]), train[0]) != score:
            raise ValueError("Invalid training replay")
    winner = max(
        scores,
        key=lambda m: (
            scores[m]["reward"],
            scores[m]["accepted"],
            -scores[m]["offers"],
        ),
    )
    selection = dict(winner=winner, training=scores, plan_hash=sha(out / "plan.json"))
    if (out / "frozen.json").exists() and read(out / "frozen.json") != selection:
        raise ValueError("Prior selection differs")
    save(out / "frozen.json", selection)
    print("Frozen", winner, flush=True)
    if any(sha(f) != lock["hashes"][f.name] for f in files):
        raise ValueError("Changed source")
    if winner in MODES:
        score = trial(out / "test" / winner, test, [agent, winner], 3)
    else:
        score = read(base / "results.json")["test"]
    if verify(Path(score["folder"]), test[0]) != score:
        raise ValueError("Invalid test replay")
    save(out / "results.json", dict(**selection, test=score))
    print(score)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--env-file", type=Path, default=HERE.parents[3] / ".env")
    args = parser.parse_args()
    config = read(args.base / "plan.json")["config"]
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
    extend(args.base.resolve(), args.output.resolve())
