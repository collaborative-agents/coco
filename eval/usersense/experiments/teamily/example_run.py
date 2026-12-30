"""Fit a persona-specific example bank only from verified first-half trials."""

import argparse
import json
import os
from pathlib import Path
from dotenv import dotenv_values
from general_run import SUBJECTS, HERE
from replay import read, save, sha, split_all, trial, verify


def fit(case, training):
    records = {w["event"]["id"]: {"id": w["event"]["id"]} for w in case["windows"]}
    for mode in ("selective", "review", "general"):
        folder = Path(training[mode]["folder"])
        if verify(folder, case) != training[mode]:
            raise ValueError("Invalid training trial")
        for line in (folder / "decisions.jsonl").read_text().splitlines():
            row = json.loads(line)
            if row["reward"]:
                key = "accepted" if row["reward"] > 0 else "rejected"
                records[row["trigger_id"]].setdefault(
                    key, row["prediction"]["support"][0]["tasks"][0]
                )
    return list(records.values())


def lock(path, data):
    if path.exists() and data != read(path):
        raise ValueError("Changed experiment")
    save(path, data)


def run(root, persona, out):
    plan = read(root / "plan.json")
    frozen = read(root / "frozen.json")
    if frozen["plan_hash"] != sha(root / "plan.json"):
        raise ValueError("Changed parent plan")
    cfg = plan["config"]
    train, test = split_all(Path(cfg["data"]), cfg["cutoff_ns"], cfg["judge"])[0][
        SUBJECTS[persona]
    ]
    out.mkdir(parents=True, exist_ok=True)
    bank = out / "examples.json"
    lock(bank, dict(persona=persona, rows=fit(train[0], frozen["training"])))
    agent = HERE / "example_gate.py"
    files = [agent, Path(__file__), bank, root / "frozen.json"]
    for name, expected in plan["hashes"].items():
        p = HERE / name
        if name == "sqlite_observer.py":
            p = HERE.parents[1] / "examples" / name
        elif name == "inference.py":
            p = HERE.parents[1] / "src/usersense" / name
        if sha(p) != expected:
            raise ValueError("Changed policy source")
        files.append(p)
    hashes = {p.name: sha(p) for p in files}
    lock(out / "plan.json", dict(config=cfg, hashes=hashes, persona=persona))
    command = [agent, bank]
    score = trial(out / "train/examples", train, command, 3)
    selection = dict(
        winner="examples",
        training={"examples": score},
        plan_hash=sha(out / "plan.json"),
    )
    lock(out / "frozen.json", selection)
    print("Frozen", score, flush=True)
    if any(sha(p) != hashes[p.name] for p in files):
        raise ValueError("Changed inputs")
    result = trial(out / "test/examples", test, command, 3)
    lock(out / "results.json", dict(**selection, test=result))
    print(result)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("persona", choices=SUBJECTS)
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
    run(args.root.resolve(), args.persona, args.output.resolve())
