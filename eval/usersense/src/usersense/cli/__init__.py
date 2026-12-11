"""Command-line interface for replaying recorded user activity."""

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path
from statistics import mean

from usersense.cli.persona import run_persona
from usersense.metrics.proactive_support import proactive_support_metrics
from usersense.models.replies import AdapterError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data", type=Path, required=True, help="Mounted trajectory root"
    )
    parser.add_argument(
        "--task-judge-url",
        help="Optional OpenAI-compatible judge base URL, including /v1",
    )
    parser.add_argument(
        "--task-judge-model", help="Model for semantic candidate matching"
    )
    subjects = parser.add_mutually_exclusive_group()
    subjects.add_argument("--persona", default="02-qiao")
    subjects.add_argument(
        "--all-personas",
        action="store_true",
        help="Replay every persona across all days and report the mean workflow reward",
    )
    parser.add_argument("--day", help="Single replay day (default day-1)")
    parser.add_argument(
        "--workflow-reference",
        type=Path,
        help="Reviewed workflow intervals JSONL for this persona",
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--all-days",
        action="store_true",
        help="Replay this persona’s recorded days in one adapter process",
    )
    parser.add_argument(
        "--replay-fraction",
        type=float,
        default=1.0,
        help="Replay this fraction of each day's windows as a contiguous excerpt (default: 1)",
    )
    parser.add_argument(
        "--support-positive-fraction",
        type=float,
        help="Target share of held-out excerpt windows labeled as needing support (0 to 1)",
    )
    selection.add_argument(
        "--all-windows",
        action="store_true",
        help="Replay the entire day in one adapter process",
    )
    selection.add_argument(
        "--point", type=int, default=None, help="1-based proactive support window"
    )
    selection.add_argument(
        "--start-window", type=int, help="First window in a within-day split (1-based)"
    )
    parser.add_argument(
        "--train-windows", type=int, help="Number of windows before feedback"
    )
    parser.add_argument(
        "--test-windows", type=int, help="Number of held-out windows after feedback"
    )
    media = parser.add_mutually_exclusive_group()
    media.add_argument(
        "--window-images",
        action="store_true",
        help="Include up to three screenshots from within each activity window",
    )
    media.add_argument(
        "--screen", action="store_true", help="Include the latest aligned frame"
    )
    parser.add_argument(
        "--reference", type=Path, help="Override the published support judgment"
    )
    parser.add_argument(
        "--timeout",
        type=float,
        help="Adapter wall-clock budget in seconds (default 3600 for a split, 300 otherwise)",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--preview", action="store_true", help="Print just the activity trigger"
    )
    mode.add_argument(
        "--agent",
        nargs=argparse.REMAINDER,
        help="Adapter command and arguments (last option)",
    )
    args = parser.parse_args()
    if not 0 < args.replay_fraction <= 1:
        parser.error("--replay-fraction must be greater than 0 and at most 1")
    if (
        args.support_positive_fraction is not None
        and not 0 <= args.support_positive_fraction <= 1
    ):
        parser.error("--support-positive-fraction must be between 0 and 1")
    if args.replay_fraction < 1 or args.support_positive_fraction is not None:
        if not (args.all_days or args.all_personas):
            parser.error("Persona sampling requires --all-days or --all-personas")
        if args.support_positive_fraction is not None and args.replay_fraction == 1:
            parser.error(
                "--support-positive-fraction requires a --replay-fraction smaller than 1"
            )
    period = (args.start_window, args.train_windows, args.test_windows)
    if any(value is not None for value in period):
        if not all(value is not None and value > 0 for value in period):
            parser.error(
                "Provide positive --start-window, --train-windows and --test-windows together"
            )
        if args.all_personas or args.reference:
            parser.error(
                "A within-day split selects one persona and uses its window labels"
            )
    if args.timeout is None:
        args.timeout = 3600 if args.start_window else 300
    if (
        (args.point is not None and args.point < 1)
        or not math.isfinite(args.timeout)
        or args.timeout <= 0
    ):
        parser.error("--point and --timeout must be positive and finite")
    if bool(args.task_judge_url) != bool(args.task_judge_model):
        parser.error(
            "Specify both --task-judge-url and --task-judge-model for semantic matching"
        )
    if args.agent == []:
        parser.error("--agent requires an executable")
    if (args.all_days or args.all_personas) and (args.day or args.point is not None):
        parser.error("Select either a single day/point or all days")
    if args.workflow_reference and not (
        args.all_days or args.all_personas or args.all_windows or args.start_window
    ):
        parser.error(
            "--workflow-reference requires a day, persona, or window-period replay"
        )
    if args.all_personas and args.workflow_reference:
        parser.error(
            "For --all-personas, use each subject's label/reviewed_workflows.jsonl"
        )
    if args.reference and (args.all_days or args.all_personas or args.all_windows):
        parser.error("--reference is a single-window support override")
    try:
        if args.all_personas:
            personas = sorted(
                path.parent.name
                for path in args.data.glob("*/simulation")
                if path.is_dir()
            )
            if not personas:
                raise ValueError(f"No recorded personas under {args.data}")
            reports = [run_persona(args, name) for name in personas]
            if args.preview:
                return
            rewards = [
                r["workflow_identity"]["reward"]
                for r in reports
                if r["workflow_identity"]["reward"] is not None
            ]
            result = {
                "personas": reports,
                "proactive_support": proactive_support_metrics(
                    w for r in reports for w in r["windows"]
                ),
                "workflow_identity": {
                    "macro_reward": mean(rewards) if rewards else None,
                    "scored_personas": len(rewards),
                    "total_personas": len(reports),
                },
            }
        else:
            result = run_persona(args, args.persona)
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except AdapterError as exc:
        sys.exit(f"{exc.code}: {exc}")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
