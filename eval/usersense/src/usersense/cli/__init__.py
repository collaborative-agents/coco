"""Replay all selected windows with immediate binary feedback."""

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path
from statistics import mean

from usersense.cli.persona import run_persona
from usersense.data.benchmarks import DATASETS, OSWORLD, SINGLE_PERSONA
from usersense.models.replies import AdapterError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=DATASETS, default="desktop")
    parser.add_argument("--data", type=Path, required=True)
    subjects = parser.add_mutually_exclusive_group()
    subjects.add_argument(
        "--persona", help="Persona for desktop, Teamily, KnowU or OSWorld-Persona"
    )
    subjects.add_argument("--all-personas", action="store_true")
    days = parser.add_mutually_exclusive_group()
    days.add_argument("--all-days", action="store_true")
    days.add_argument("--day")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--point", type=int)
    selection.add_argument("--start-window", type=int, default=1)
    selection.add_argument(
        "--all-windows", action="store_true", help="Replay the full day (default)"
    )
    parser.add_argument("--count", type=int)
    parser.add_argument("--replay-fraction", type=float, default=1)
    parser.add_argument("--workflow-reference", type=Path)
    parser.add_argument("--task-judge-url")
    parser.add_argument("--task-judge-model")
    parser.add_argument("--timeout", type=float, default=604800)
    parser.add_argument(
        "--trial-dir", type=Path, help="New directory for private decisions and reports"
    )
    parser.add_argument("--sqlite-context", action="store_true")
    media = parser.add_mutually_exclusive_group()
    media.add_argument("--window-images", action="store_true")
    media.add_argument("--screen", action="store_true")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--agent", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.dataset in SINGLE_PERSONA:
        if args.persona is not None or args.all_personas:
            parser.error(
                f"{args.dataset} uses one persona. Omit persona flags and use --day to select a recording."
            )
        args.persona = args.dataset
    elif not args.persona and not args.all_personas:
        parser.error("Choose --persona or --all-personas")
    if args.sqlite_context and not args.trial_dir:
        parser.error("SQLite context requires --trial-dir")
    if args.point is not None and (args.point < 1 or args.count is not None):
        parser.error("Use a positive --point without --count")
    if args.replay_fraction != 1 and (args.point or args.count is not None):
        parser.error("Choose either --replay-fraction or an explicit window count")
    if args.all_personas and (args.workflow_reference or args.day):
        parser.error(
            "--all-personas uses all days and each person's own workflow references"
        )
    if args.agent == [] or not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("Specify an adapter executable and a positive timeout")
    if bool(args.task_judge_url) != bool(args.task_judge_model):
        parser.error("Provide both --task-judge-url and --task-judge-model")
    try:
        if args.all_personas:
            names = (
                sorted(p.stem for p in args.data.glob("*.json"))
                if args.dataset == "knowu"
                else sorted(
                    p.name
                    for p in args.data.iterdir()
                    if (
                        (p / "index.json").is_file()
                        if args.dataset == "teamily"
                        else (p / "test/annotations.json").is_file()
                        if args.dataset == OSWORLD
                        else any((p / d).is_dir() for d in ("simulation", "recording"))
                    )
                )
            )
            if not names:
                raise ValueError("No recordings found")
            reports = [run_persona(args, name) for name in names]
            if args.preview:
                return
            rates = [r["proactive_support"]["reward_per_hour"] for r in reports]
            workflow = [
                r["workflow_identity"]["reward"]
                for r in reports
                if r["workflow_identity"]["reward"] is not None
            ]
            result = {
                "personas": reports,
                "proactive_support": {
                    "macro_reward_per_hour": mean(rates) if None not in rates else None
                },
                "workflow_identity": {
                    "macro_reward": mean(workflow) if workflow else None,
                    "scored_personas": len(workflow),
                    "total_personas": len(reports),
                },
            }
        else:
            result = run_persona(args, args.persona)
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except AdapterError as exc:
        sys.exit(f"{exc.code}: {exc}")
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
