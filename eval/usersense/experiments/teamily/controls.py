"""Run paired control agents on the same cold-start test suffix."""

import argparse
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dotenv import dotenv_values
from replay import read, save, sha, split_all, trial


def run(args):
    config = read(args.root / "config.json")
    judge = config["judge"]
    key = os.environ.pop("NV_INFERENCE_API_KEY", None) or dotenv_values(
        args.env_file
    ).get("NV_INFERENCE_API_KEY")
    if not key:
        raise ValueError("Set NV_INFERENCE_API_KEY")
    os.environ.update(
        OBSERVER_MODEL=config["model"],
        HOSTED_VLLM_API_BASE=judge["endpoint"],
        HOSTED_VLLM_API_KEY=key,
        USERSENSE_TASK_JUDGE_API_KEY=key,
    )
    pairs, split = split_all(Path(config["data"]), config["cutoff_ns"], judge)
    agents = {"baseline": args.baseline.resolve()}
    if args.fixed:
        agents["fixed"] = args.fixed.resolve()
    plan = dict(
        config=config, split=split, agents={k: sha(v) for k, v in agents.items()}
    )
    path = args.root / "controls.json"
    if path.exists():
        if read(path) != plan:
            raise ValueError("Controls changed. Choose a new output directory.")
    else:
        if any((args.root / arm).exists() for arm in agents):
            raise ValueError("Use a fresh output directory for controls")
        save(path, plan)

    def evaluate(job):
        arm, name = job
        return trial(args.root / arm / name, pairs[name][1], [agents[arm]], 2)

    with ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(evaluate, [(arm, name) for arm in agents for name in pairs]))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "--baseline",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "examples/sqlite_observer.py",
    )
    parser.add_argument(
        "--fixed", type=Path, help="Optional frozen SQLite-freehand adapter"
    )
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument(
        "--env-file", type=Path, default=Path(__file__).resolve().parents[4] / ".env"
    )
    run(parser.parse_args())
