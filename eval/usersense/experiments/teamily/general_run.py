"""Select a broader persona policy on the first half, then score the second."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from dotenv import dotenv_values

from replay import read, save, sha, split_all, trial

HERE = Path(__file__).resolve().parent
SUBJECTS = {"qa_c": "ep03_qa_c", "ops_b": "ep04_ops_b", "qa_d": "ep05_qa_d"}


def run(config, persona, out):
    name = SUBJECTS[persona]
    pairs, info = split_all(Path(config["data"]), config["cutoff_ns"], config["judge"])
    train, test = pairs[name]
    if len(train[1]) != (len(train[1]) + len(test[1])) // 2:
        raise ValueError("Expected chronological half split")
    out.mkdir(parents=True, exist_ok=True)
    commands = {
        "general": [HERE / f"{persona}_general.py"],
        "review": [HERE / "general_review.py", persona],
    }
    files = [
        *HERE.glob(f"{persona}_*.py"),
        *HERE.glob("general_*.py"),
        *HERE.glob("manager_*.py"),
        *HERE.glob("meta_*.py"),
        *(HERE / f for f in ("policy.py", "agent.py", "reward_agent.py", "replay.py")),
        HERE.parents[1] / "examples/sqlite_observer.py",
        HERE.parents[1] / "src/usersense/inference.py",
    ]
    plan = dict(
        config=config,
        split=info["subjects"][name],
        hashes={p.name: sha(p) for p in files},
        modes=list(commands),
    )
    if (out / "plan.json").exists() and read(out / "plan.json") != plan:
        raise ValueError("Changed run, use a new directory")
    save(out / "plan.json", plan)

    def evaluate(mode):
        return trial(out / "train" / mode, train, commands[mode], 3)

    with ThreadPoolExecutor(len(commands)) as pool:
        results = dict(zip(commands, pool.map(evaluate, commands), strict=True))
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
    print("Frozen", winner, {m: s["reward"] for m, s in results.items()}, flush=True)
    if any(sha(p) != plan["hashes"][p.name] for p in files):
        raise ValueError("Code changed during training")
    score = trial(out / "test" / winner, test, commands[winner], 3)
    save(out / "results.json", dict(**selection, test=score))
    print(score, flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("persona", choices=SUBJECTS)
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
    run(config, args.persona, args.output.resolve())
