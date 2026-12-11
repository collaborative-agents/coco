"""Materialize a standalone foreground UserSense Harbor task from a persona."""

import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
import tomllib
from pathlib import Path

import usersense
from usersense.data.trajectory import (
    WindowImages,
    split_window_period,
    support_window_points,
)
from usersense.metrics.workflow import (
    period_references,
    published_intervals,
    reviewed_intervals,
)
from usersense.models.events import replay_event
from usersense.replay import preference_feedback

HERE = Path(__file__).resolve().parent


def build(
    data,
    persona,
    out,
    day=None,
    period=None,
    *,
    train_percent=None,
    window_images=False,
):
    if train_percent is not None and (
        not day or period is not None or not 0 < train_percent < 100
    ):
        raise ValueError("Use --train-percent (1–99) with --day and no window counts")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", persona):
        raise ValueError(
            "Use a lowercase persona directory name with letters, digits or hyphens"
        )
    if out.exists():
        raise ValueError(f"Choose a new task directory: {out}")
    subject = data / persona
    days = sorted(
        (
            p.name
            for p in (subject / "simulation").glob("day-*")
            if p.is_dir() and p.name[4:].isdigit()
        ),
        key=lambda d: int(d[4:]),
    )
    if not days or (day and day not in days):
        raise ValueError(f"No matching recording for {persona}")
    origin = int(days[0][4:])
    reviewed_path = subject / "label/reviewed_workflows.jsonl"
    days = [day] if day else days
    reviewed = (
        reviewed_intervals(reviewed_path, days) if reviewed_path.is_file() else {}
    )
    events = [
        {
            "type": "start",
            "id": "start-1",
            "version": 1,
            "modalities": (
                ["foreground", "screen"] if window_images else ["foreground"]
            ),
        }
    ]
    case = {
        "persona": persona,
        "profile": "foreground+screen" if window_images else "foreground",
        "days": {},
        "windows": [],
        "feedback_examples": 0,
        "training_day": days[0],
        "reviewed_reference_available": reviewed_path.is_file(),
    }
    for name in days:
        labels = subject / "label" / name / "labels/need_support_steps.jsonl"
        points = support_window_points(
            subject / "simulation" / name / "session/raw", labels, persona, name
        )
        if train_percent is not None:
            points = list(points)
            count = len(points) * train_percent // 100
            period = (1, count, len(points) - count)
        if period:
            training, test = split_window_period(points, *period)
            case["split"] = {
                "start_window": period[0],
                "train_windows": len(training),
                "test_windows": len(test),
                "cutoff_ns": training[-1][0]["payload"]["end_ns"],
            }
        elif name == days[0]:
            training, test = list(points), []
        else:
            training, test = [], list(points)
        selected = training + test
        if not selected:
            raise ValueError(f"No windows in {persona}/{name}")
        for i, (event, reference) in enumerate(selected):
            event["day_start_offset_ms"] = (int(name[4:]) - origin) * 86_400_000
            events.append(event)
            case["windows"].append(
                {
                    "event": {
                        "id": event["id"],
                        "day": name,
                        "payload": {
                            k: event["payload"][k] for k in ("start_ns", "end_ns")
                        },
                    },
                    "reference": reference,
                    "training": i < len(training),
                }
            )
            if i + 1 == len(training):
                feedback = preference_feedback(training)
                if feedback:
                    events.append(feedback)
                    case["feedback_examples"] = len(feedback["payload"]["examples"])
        spans = {
            "reviewed": reviewed.get(name, []),
            "published": published_intervals(labels),
        }
        if period:
            spans = period_references(selected, **spans)
        case["days"][name] = spans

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
        image_day = None
        window_number = 0
        total = len(case["windows"])
        with (service / "events.jsonl").open("wb") as stream:
            for event in events:
                if event.get("kind") == "activity":
                    window_number += 1
                    print(
                        f"Exporting window {window_number}/{total} | {event['id']}",
                        file=sys.stderr,
                        flush=True,
                    )
                if window_images and event.get("kind") == "activity":
                    if image_day != event["day"]:
                        image_day = event["day"]
                        images = WindowImages(
                            subject / "simulation" / image_day / "session/raw"
                        )
                    images.attach(event)
                line = replay_event.validate_python(event).model_dump_json(
                    exclude_unset=True
                )
                data_line = (line + "\n").encode()
                stream.write(data_line)
                digest.update(data_line)
                if window_images and event.get("kind") == "activity":
                    del event["payload"]["activity"]["screens"]
        private = json.dumps(case, ensure_ascii=False)
        (verifier / "case.json").write_text(private)
        digest.update(b"\0" + private.encode())
        digest = digest.hexdigest()
        config = task / "task.toml"
        config.write_text(
            config.read_text()
            .replace(
                'profile = "foreground"',
                'profile = "foreground+screen"'
                if window_images
                else 'profile = "foreground"',
            )
            .replace("PERSONA", persona)
            .replace("CASE_ID", digest[:12])
            .replace("RECORDING_DIGEST", digest)
        )
        task.rename(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--persona", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--day", help="Select a within-day smoke period")
    parser.add_argument("--start-window", type=int)
    parser.add_argument("--train-windows", type=int)
    parser.add_argument("--test-windows", type=int)
    parser.add_argument(
        "--train-percent",
        type=int,
        help="Train on the earliest percentage of a day and test on the rest",
    )
    parser.add_argument(
        "--window-images",
        action="store_true",
        help="Include up to three screenshots from within each activity window",
    )
    args = parser.parse_args()
    period = (args.start_window, args.train_windows, args.test_windows)
    if (
        args.train_percent is None
        and any(x is not None for x in (*period, args.day))
        and not all(x is not None for x in (*period, args.day))
    ):
        parser.error(
            "Use --day, --start-window, --train-windows and --test-windows together"
        )
    try:
        build(
            args.data,
            args.persona,
            args.out,
            args.day,
            period if any(x is not None for x in period) else None,
            train_percent=args.train_percent,
            window_images=args.window_images,
        )
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(args.out)


if __name__ == "__main__":
    main()
