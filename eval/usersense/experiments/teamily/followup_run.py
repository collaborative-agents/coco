"""Exploratory replay after error analysis. Never use these scores as held-out estimates."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from dotenv import dotenv_values
from example_run import lock
from general_run import HERE, SUBJECTS
from replay import read, sha, split_all, trial, verify


def run(config, out, workers):
    pairs, info = split_all(Path(config["data"]), config["cutoff_ns"], config["judge"])
    out.mkdir(parents=True, exist_ok=True)
    agent = HERE / "followup_agent.py"
    files = [
        agent,
        Path(__file__),
        HERE.parents[1] / "examples/sqlite_observer.py",
        *(
            HERE / n
            for n in (
                "replay.py",
                "manager_policy.py",
                "ops_b_agent.py",
                "qa_c_agent.py",
                "qa_c_focus.py",
                "qa_d_agent.py",
                "qa_d_focus.py",
            )
        ),
    ]
    hashes = {p.name: sha(p) for p in files}
    lock(
        out / "plan.json",
        dict(config=config, hashes=hashes, split=info, exploratory=True),
    )

    def evaluate(n, part):
        name = ("train", "test")[part]
        pair = pairs[n][part]
        result = trial(out / n / name, pair, [agent, pair[0]["supported_person"]], 2)
        if result != verify(Path(result["folder"]), pair[0]):
            raise ValueError("Invalid ledger")
        print(
            n, name, result["reward"], result["accepted"], result["offers"], flush=True
        )
        return result

    with ThreadPoolExecutor(workers) as pool:
        futures = {
            (n, i): pool.submit(evaluate, n, i)
            for i in (1, 0)
            for n in SUBJECTS.values()
        }
        results = {
            label: {n: futures[n, i].result() for n in SUBJECTS.values()}
            for i, label in enumerate(("train", "test"))
        }
    if any(sha(p) != hashes[p.name] for p in files):
        raise ValueError("Source changed")
    lock(out / "results.json", results)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--env-file", type=Path, default=HERE.parents[3] / ".env")
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    cfg = read(args.config)
    secret = os.environ.pop("NV_INFERENCE_API_KEY", None) or dotenv_values(
        args.env_file
    ).get("NV_INFERENCE_API_KEY")
    if not secret:
        parser.error("Set NV_INFERENCE_API_KEY")
    os.environ.update(
        OBSERVER_MODEL=cfg["model"],
        HOSTED_VLLM_API_BASE=cfg["judge"]["endpoint"],
        HOSTED_VLLM_API_KEY=secret,
        USERSENSE_TASK_JUDGE_API_KEY=secret,
    )
    run(cfg, args.output.resolve(), args.workers)
