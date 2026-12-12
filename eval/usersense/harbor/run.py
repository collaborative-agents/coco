#!/usr/bin/env -S uv run --locked python
"""Export a configured UserSense day and launch an observer against it with Harbor."""

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from dotenv import dotenv_values

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", nargs="?", type=Path, default=HERE / "example.toml")
    parser.add_argument(
        "--window-images",
        action="store_true",
        default=None,
        help="Include up to three screenshots from within each activity window",
    )
    parser.add_argument(
        "--agent", choices=["coco", "sqlite", "sqlite-freehand", "openjev"]
    )
    parser.add_argument(
        "--reuse-task", type=Path, help="Prepared Harbor task directory to reuse"
    )
    args = parser.parse_args()
    with args.config.open("rb") as stream:
        config = tomllib.load(stream)
    agent = args.agent or config.get("agent", "coco")
    window_images = (
        config.get("window_images", True)
        if args.window_images is None
        else args.window_images
    )
    if agent not in ("coco", "sqlite", "sqlite-freehand", "openjev"):
        parser.error('agent must be "coco", "sqlite", "sqlite-freehand", or "openjev"')
    if type(window_images) is not bool:
        parser.error("window_images must be a TOML boolean")
    max_queries = config.get("max_queries_per_window", 2)
    if type(max_queries) is not int or max_queries < 0:
        parser.error("max_queries_per_window must be a nonnegative TOML integer")
    counts = ("start_window", "train_windows", "test_windows")
    if "train_percent" in config and not any(k in config for k in counts):
        selection = ["--train-percent", str(config["train_percent"])]
    elif "train_percent" not in config and all(k in config for k in counts):
        selection = []
        for key in counts:
            selection.extend(["--" + key.replace("_", "-"), str(config[key])])
    elif not any(k in config for k in (*counts, "train_percent", "day")):
        selection = []
    else:
        parser.error(
            "Set either train_percent or all of start_window, train_windows and test_windows"
        )
    # Accept run files created before the shared settings were named [inference].
    inference = config.get("inference", config.get("coco"))
    if not isinstance(inference, dict):
        parser.error("Set model, endpoint and api_key_env in [inference]")
    env_file = ROOT / ".env"
    key_name = inference["api_key_env"]
    key = os.environ.get(key_name) or dotenv_values(env_file).get(key_name)
    if not key:
        parser.error(f"Set {key_name} in the repository .env or your shell")

    judge = config.get("task_judge")
    if judge is not None:
        if not isinstance(judge, dict) or not all(
            isinstance(judge.get(k), str) and judge[k].strip()
            for k in ("model", "endpoint")
        ):
            parser.error("Set model and endpoint in [task_judge]")
        provider = judge.get("provider", "openai")
        if provider not in ("openai", "openjev"):
            parser.error("task_judge.provider must be openai or openjev")
        judge_key_name = judge.get("api_key_env")
        judge_key = (
            (
                os.environ.get(judge_key_name)
                or dotenv_values(env_file).get(judge_key_name)
            )
            if judge_key_name
            else None
        )
        if judge_key_name and not judge_key:
            parser.error(f"Set {judge_key_name} for the task judge")

    output = ROOT / "logs/usersense"
    output.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(dir=output, prefix="harbor-"))
    task = run_dir / "task"
    print(f"Harbor run directory: {run_dir}", flush=True)
    # uv starts this launcher in Coco's environment. The exporter has its own lockfile.
    env = os.environ.copy()
    env.pop("VIRTUAL_ENV", None)
    exported = subprocess.run(
        [
            "uv",
            "run",
            "--locked",
            "--project",
            "eval/usersense",
            "python",
            HERE / "build_task.py",
            *(["--window-images"] if window_images else []),
            "--data",
            config["data"],
            "--persona",
            config["persona"],
            *(["--day", config["day"]] if "day" in config else []),
            *selection,
            *(["--judge-context"] if judge is not None else []),
            *(["--reuse-task", args.reuse_task.resolve()] if args.reuse_task else []),
            "--out",
            task,
        ],
        cwd=ROOT,
        env=env,
    )
    if exported.returncode:
        return exported.returncode
    if judge is not None:
        settings = {
            "provider": provider,
            "model": judge["model"],
            "endpoint": judge["endpoint"],
        }
        (task / "tests/task_judge.json").write_text(json.dumps(settings))
        manifest = task / "task.toml"
        content = manifest.read_text().replace(
            "timeout_sec = 300", "timeout_sec = 604800"
        )
        if judge_key:
            env["USERSENSE_TASK_JUDGE_API_KEY"] = judge_key
            content += '\n[verifier.env]\nUSERSENSE_TASK_JUDGE_API_KEY = "${USERSENSE_TASK_JUDGE_API_KEY}"\n'
        manifest.write_text(content)
    adapter = [
        sys.executable,
        str(HERE.parent / "examples/coco_baseline.py"),
        "--quiet-training",
    ]
    if agent in ("sqlite", "sqlite-freehand"):
        adapter = [
            sys.executable,
            str(HERE.parent / "examples/sqlite_observer.py"),
            "--max-queries-per-window",
            str(max_queries),
        ]
    if agent == "openjev":
        adapter = [sys.executable, str(HERE.parent / "examples/openjev_router.py")]
    elif env_file.is_file():
        adapter.extend(["--env-file", str(env_file)])
    env.update(
        OBSERVER_MODEL=inference["model"],
        TUTOR_MODEL=inference["model"],
        HOSTED_VLLM_API_BASE=inference["endpoint"],
        HOSTED_VLLM_API_KEY=key,
        COCO_HOSTED_MODEL_ROUTES="",
        PYTHONPATH=os.pathsep.join(filter(None, (str(HERE), env.get("PYTHONPATH")))),
    )
    if agent in ("sqlite-freehand", "openjev"):
        with (task / "tests/case.json").open() as stream:
            total = len(json.load(stream)["windows"])
        if agent == "sqlite-freehand":
            adapter.extend(["--freehand-total-queries", str(total * max_queries)])
        env["USERSENSE_TOTAL_WINDOWS"] = str(total)
        print(f"Starting Harbor replay for {total} windows", flush=True)
    return subprocess.call(
        [
            "uvx",
            "--from",
            "harbor==0.28.0",
            "harbor",
            "run",
            *(["--yes"] if judge is not None else []),
            "-p",
            task,
            "-a",
            "jsonl_agent:JsonlAgent",
            "--ak",
            f"command={shlex.join(adapter)}",
            *(
                ["--ak", "sqlite_context=true"]
                if agent in ("sqlite", "sqlite-freehand", "openjev")
                else []
            ),
            "--jobs-dir",
            run_dir / "jobs",
        ],
        cwd=ROOT,
        env=env,
    )


if __name__ == "__main__":
    sys.exit(main())
