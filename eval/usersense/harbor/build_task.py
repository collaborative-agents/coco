"""Materialize a standalone foreground UserSense Harbor task from a persona."""

import argparse
import hashlib
import json
import re
import shutil
import tempfile
import tomllib
from pathlib import Path

import usersense
from usersense.data.benchmarks import DATASETS, SINGLE_PERSONA
from usersense.data.trajectory import prepare, with_media
from usersense.models.events import replay_event
from usersense.protocol import start_event

HERE = Path(__file__).resolve().parent


def build(
    data,
    persona,
    out,
    day=None,
    *,
    dataset="desktop",
    start_window=1,
    count=None,
    window_images=False,
    reuse_task=None,
    task_judge=None,
):
    if dataset in SINGLE_PERSONA:
        if persona is not None:
            raise ValueError(
                f"{dataset} uses one persona. Omit persona and select recordings by day."
            )
        persona = dataset
    if not persona or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", persona):
        raise ValueError("Invalid persona directory name")
    if out.exists():
        raise ValueError(f"Choose a new task directory: {out}")
    subject = data / persona
    case, activities = prepare(
        subject,
        day,
        dataset=dataset,
        start_window=start_window,
        count=count,
        profile="foreground+screen" if window_images else "foreground",
        task_judge=task_judge,
    )
    start = start_event(case["profile"])
    package = Path(usersense.__file__).parent
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        task = Path(tmp) / "task"
        shutil.copytree(
            HERE / "template", task, ignore=shutil.ignore_patterns("__pycache__")
        )
        service = task / "environment/replay"
        verifier = task / "tests"
        environment = task / "environment"
        shutil.copytree(
            package / "models",
            environment / "usersense/models",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        shutil.copy(package / "__init__.py", environment / "usersense/__init__.py")
        lock = tomllib.loads((HERE.parent / "uv.lock").read_text())
        requirements = [
            f"{p['name']}=={p['version']}"
            for p in lock["package"]
            if p["name"] != "usersense"
        ]
        (environment / "constraints.txt").write_text("\n".join(requirements) + "\n")
        for directory in (service, verifier):
            shutil.copytree(
                package,
                directory / "usersense",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            (directory / "requirements.txt").write_text("\n".join(requirements) + "\n")
        digest = hashlib.sha256()
        private = json.dumps(case, ensure_ascii=False)
        events_file = service / "events.jsonl"
        (service / "case.json").write_text(private)
        if reuse_task is None:
            from itertools import chain

            with events_file.open("wb") as stream:
                for event in chain(
                    [start], with_media(subject, activities, case["profile"])
                ):
                    line = replay_event.validate_python(event).model_dump_json(
                        exclude_unset=True
                    )
                    data_line = (line + "\n").encode()
                    stream.write(data_line)
                    digest.update(data_line)
        else:
            cached_case = (reuse_task / "tests/case.json").read_text()
            if json.loads(cached_case) != json.loads(private):
                raise ValueError(
                    "Prepared task does not match the requested persona, windows, rubric, judge or profile"
                )
            print(f"Reusing prepared events from {reuse_task}", flush=True)
            with (
                (reuse_task / "environment/replay/events.jsonl").open("rb") as src,
                events_file.open("wb") as dst,
            ):
                while chunk := src.read(1024 * 1024):
                    digest.update(chunk)
                    dst.write(chunk)
            cached_digest = digest.copy()
            cached_digest.update(b"\0" + cached_case.encode())
            metadata = tomllib.loads((reuse_task / "task.toml").read_text())["metadata"]
            if cached_digest.hexdigest() != metadata["recording_sha256"]:
                raise ValueError(
                    "Prepared event stream failed its recording digest check"
                )
        (verifier / "case.json").write_text(private)
        digest.update(b"\0" + private.encode())
        digest = digest.hexdigest()
        config = task / "task.toml"
        config.write_text(
            config.read_text()
            .replace(
                'profile = "foreground"',
                f'profile = "{case["profile"]}"',
            )
            .replace("PERSONA", persona)
            .replace("CASE_ID", digest[:12])
            .replace("RECORDING_DIGEST", digest)
        )
        task.rename(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=DATASETS, default="desktop")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument(
        "--persona", help="Persona for desktop, Teamily, KnowU or OSWorld-Persona"
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--day")
    parser.add_argument("--start-window", type=int, default=1)
    parser.add_argument("--count", type=int)
    parser.add_argument("--window-images", action="store_true")
    parser.add_argument("--reuse-task", type=Path)
    parser.add_argument("--task-judge-url")
    parser.add_argument("--task-judge-model")
    args = parser.parse_args()
    if bool(args.task_judge_url) != bool(args.task_judge_model):
        parser.error("Provide both judge URL and model")
    judge = (
        {"model": args.task_judge_model, "endpoint": args.task_judge_url}
        if args.task_judge_model
        else None
    )
    try:
        build(
            args.data,
            args.persona,
            args.out,
            args.day,
            dataset=args.dataset,
            start_window=args.start_window,
            count=args.count,
            window_images=args.window_images,
            reuse_task=args.reuse_task,
            task_judge=judge,
        )
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(args.out)


if __name__ == "__main__":
    main()
