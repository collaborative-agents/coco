"""Select recorded windows and drive one persistent adapter process per persona."""

import asyncio
import json
from contextlib import ExitStack, closing

from usersense.cli.jsonl import run_agent
from usersense.data.benchmarks import OSWORLD, SINGLE_PERSONA
from usersense.data.replay_store import ReplayStore
from usersense.data.trajectory import prepare, with_media
from usersense.env import UserSenseEnv
from usersense.protocol import AgentSession


def run_persona(args, persona):
    subject = args.data / persona
    profile = "foreground+screen" if args.window_images else "foreground"
    if args.screen:
        profile = "foreground+latest"
    config = None
    if args.task_judge_url:
        config = {"endpoint": args.task_judge_url, "model": args.task_judge_model}
    day = args.day
    if not day and not (
        args.all_days or args.all_personas or args.dataset in (*SINGLE_PERSONA, OSWORLD)
    ):
        day = "day-1"
    case, events = prepare(
        subject,
        day,
        dataset=args.dataset,
        start_window=args.point or args.start_window,
        count=1 if args.point else args.count,
        fraction=args.replay_fraction,
        profile=profile,
        workflow_reference=args.workflow_reference,
        task_judge=config,
    )

    def activities():
        return with_media(subject, events, case["profile"])

    if args.preview:
        for event in activities():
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
        env = stack.enter_context(UserSenseEnv(case, activities))
        session = AgentSession(env, case["profile"], journal)
        asyncio.run(
            run_agent(session, command, timeout, store=store, agent_dir=agent_dir)
        )
        rewards, report = env.evaluate_task_performance()
        if folder:
            for key, value in (("report", report), ("reward", rewards)):
                (folder / f"{key}.json").write_text(json.dumps(value, indent=2) + "\n")
        return report
