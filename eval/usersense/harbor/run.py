#!/usr/bin/env -S uv run --locked --project eval/usersense python
"""Run the same UserSense task locally or in Harbor."""

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from build_task import build
from dotenv import dotenv_values
from usersense.cli.persona import run_trial
from usersense.protocol import recorded_activities

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
AGENTS = ("sqlite", "sqlite-freehand", "coco", "quiet")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", nargs="?", type=Path, default=HERE / "example.toml")
    parser.add_argument(
        "--local",
        action="store_true",
        help="Run the prepared task in a local JSONL process",
    )
    parser.add_argument("--window-images", action="store_true", default=None)
    parser.add_argument("--reuse-task", type=Path)
    parser.add_argument("--agent", choices=AGENTS)
    parser.add_argument(
        "--policy",
        choices=["baseline", "selective", "evidence", "handoff", "coordination"],
    )
    args = parser.parse_args()
    config = tomllib.loads(args.config.read_text())
    if set(config) & {"train_windows", "test_windows", "train_percent"}:
        parser.error(
            "Every decision is scored. Select a day or use start_window and count."
        )
    agent = args.agent or config.get("agent", "sqlite")
    if agent not in AGENTS:
        parser.error(f"Unknown agent {agent!r}. Choose from {', '.join(AGENTS)}.")
    policy = args.policy or config.get("policy", "baseline")
    dataset = config.get("dataset", "desktop")
    images = (
        args.window_images
        if args.window_images is not None
        else config.get("window_images", dataset == "desktop")
    )
    budget = config.get("max_queries_per_window", 2)
    if type(images) is not bool or type(budget) is not int or budget < 0:
        parser.error(
            "Use boolean window_images and nonnegative integer max_queries_per_window"
        )
    allowed = {"baseline"}
    if agent == "sqlite":
        allowed.update(("selective", "evidence"))
    if agent == "sqlite-freehand" and dataset == "teamily":
        allowed.update(("handoff", "coordination"))
    if policy not in allowed:
        parser.error(f"Unsupported policy {policy!r} for {agent} on {dataset}")
    env_file = ROOT / ".env"
    keys = dotenv_values(env_file)

    def key(settings):
        name = settings.get("api_key_env")
        if not name:
            return ""
        value = os.environ.get(name) or keys.get(name)
        if not value:
            parser.error(f"Set {name} in the environment or repository .env")
        return value

    inference = config.get("inference", {})
    judge = config.get("task_judge", {})
    if agent != "quiet":
        if not isinstance(judge.get("model"), str) or not judge["model"].strip():
            parser.error("Set model in the [task_judge] table")
        for settings in (inference, judge):
            if (
                not settings.get("model")
                or not settings.get("endpoint")
                or settings.get("provider", "openai") != "openai"
            ):
                parser.error(
                    "Configure an OpenAI-compatible model and endpoint for inference and judging"
                )
        os.environ.update(
            OBSERVER_MODEL=inference["model"],
            TUTOR_MODEL=inference["model"],
            HOSTED_VLLM_API_BASE=inference["endpoint"],
            HOSTED_VLLM_API_KEY=key(inference),
            COCO_HOSTED_MODEL_ROUTES="",
            USERSENSE_TASK_JUDGE_API_KEY=key(judge),
        )
    os.environ["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(HERE), str(HERE.parent / "src"), os.getenv("PYTHONPATH")))
    )
    output = ROOT / "logs/usersense"
    output.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(dir=output, prefix="harbor-"))
    task = run_dir / "task"
    print(f"Harbor run directory: {run_dir}", flush=True)
    build(
        ROOT / config["data"],
        config.get("persona"),
        task,
        config.get("day"),
        dataset=dataset,
        start_window=config.get("start_window", 1),
        count=config.get("count"),
        window_images=images,
        reuse_task=args.reuse_task,
        task_judge={k: judge[k] for k in ("model", "endpoint")}
        if agent != "quiet"
        else None,
    )
    case = json.loads((task / "tests/case.json").read_text())
    total = len(case["windows"])
    os.environ["USERSENSE_TOTAL_WINDOWS"] = str(total)
    examples = HERE.parent / "examples"
    sqlite_context = agent in {"sqlite", "sqlite-freehand"}
    if sqlite_context:
        adapter = [
            sys.executable,
            str(examples / "sqlite_observer.py"),
            "--policy",
            policy,
            "--max-queries-per-window",
            str(budget),
        ]
        if agent == "sqlite-freehand":
            adapter += ["--freehand-total-queries", str(total * budget)]
    elif agent == "quiet":
        adapter = [sys.executable, str(examples / "quiet_agent.py")]
    else:
        adapter = [str(ROOT / ".venv/bin/python"), str(examples / "coco_baseline.py")]
        if env_file.is_file():
            adapter += ["--env-file", str(env_file)]
    if args.local:
        report = run_trial(
            case,
            lambda: recorded_activities(
                task / "environment/replay/events.jsonl", case["profile"]
            ),
            adapter,
            604800,
            run_dir / "trial",
            sqlite_context,
        )
        print(json.dumps(report["proactive_support"]))
        return 0 if report["completed"] else 1
    return subprocess.call(
        [
            "uvx",
            "--from",
            "harbor==0.28.0",
            "harbor",
            "run",
            "--yes",
            "-p",
            task,
            "-a",
            "jsonl_agent:JsonlAgent",
            "--ak",
            f"command={shlex.join(adapter)}",
            *(["--ak", "sqlite_context=true"] if sqlite_context else []),
            "--jobs-dir",
            run_dir / "jobs",
        ],
        cwd=ROOT,
    )


if __name__ == "__main__":
    sys.exit(main())
