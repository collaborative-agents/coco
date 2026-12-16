"""Select recorded windows and drive one persistent adapter process per persona."""

import asyncio
import json
from contextlib import ExitStack, closing

from usersense.data.replay_store import ReplayStore
from usersense.data.trajectory import prepare, with_media
from usersense.metrics.report import grade
from usersense.replay import replay


def run_persona(args, persona):
    subject = args.data / persona
    profile = "foreground+screen" if args.window_images else "foreground"
    if args.screen:
        profile = "foreground+latest"
    config = None
    if args.task_judge_url:
        config = {"endpoint": args.task_judge_url, "model": args.task_judge_model}
    case, events = prepare(
        subject,
        None if args.all_days or args.all_personas else args.day or "day-1",
        start_window=args.point or args.start_window,
        count=1 if args.point else args.count,
        fraction=args.replay_fraction,
        profile=profile,
        workflow_reference=args.workflow_reference,
        task_judge=config,
    )
    activities = with_media(subject, events, profile)
    if args.preview:
        for event in activities:
            print(json.dumps(event, ensure_ascii=False))
        return None
    folder = args.trial_dir
    if folder and args.all_personas:
        folder = folder / persona
    return run_trial(
        case, activities, args.agent, args.timeout, folder, args.sqlite_context
    )


def run_trial(case, activities, command, timeout, folder, sqlite_context):
    with ExitStack() as stack:
        store = journal = agent_dir = None
        if folder:
            folder.mkdir(mode=0o700, parents=True, exist_ok=False)
            journal = stack.enter_context((folder / "decisions.jsonl").open("x"))
            (folder / "case.json").write_text(json.dumps(case, ensure_ascii=False))
            if sqlite_context:
                agent_dir = folder / "agent"
                agent_dir.mkdir()
                store = stack.enter_context(
                    closing(ReplayStore(agent_dir / "replay.sqlite"))
                )
        rows, _ = asyncio.run(
            replay(
                command,
                activities,
                None,
                ["foreground", "screen"]
                if case["profile"] != "foreground"
                else ["foreground"],
                timeout,
                case=case,
                store=store,
                journal=journal,
                agent_dir=agent_dir if store else None,
            )
        )
        rewards, report = grade(case, rows)
        if folder:
            for key, value in (("report", report), ("reward", rewards)):
                (folder / f"{key}.json").write_text(json.dumps(value, indent=2) + "\n")
        return report
