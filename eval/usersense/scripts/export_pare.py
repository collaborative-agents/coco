"""Run in the upstream PARE environment. Export validated full-split scenarios."""

import argparse
import json
import os
from pathlib import Path


def project(scenario, events):
    """Identify offers by dependency, excluding completion notices and user replies."""
    completed = {e.event_id: e for e in events}
    offers = {}
    for step in scenario.events:
        reply = completed.get(step.event_id)
        if reply is None or reply.function_name() != "accept_proposal":
            continue
        parents = [
            completed[d.event_id]
            for d in step.dependencies
            if d.event_id in completed
            and completed[d.event_id].function_name() == "send_message_to_user"
        ]
        if len(parents) != 1 or parents[0].failed() or reply.failed():
            raise ValueError(f"Unresolved proposal in {scenario.scenario_id}")
        offer = parents[0]
        offers[offer.event_id] = offer.get_args()["content"]
    if not offers:
        raise ValueError(f"No accepted reference proposal in {scenario.scenario_id}")

    # PARE schedules reminder polling milliseconds after the clock tick. Treat
    # reminders due on the proposal tick as visible, even if logged just after it.
    ticks = {}
    last = max(int(completed[key].event_time) for key in offers)
    reminders = None
    for e in events:
        tick = int(e.event_time)
        if tick > last:
            continue
        row = ticks.setdefault(tick, {"time": tick, "events": [], "proposals": []})
        if e.event_id in offers:
            row["proposals"].append(offers[e.event_id])
            continue
        if (
            e.event_type.name == "CONDITION"
            or e.app_class_name() == "PAREAgentUserInterface"
        ):
            continue
        function = e.function_name()
        result = e.metadata.return_value
        if function == "get_due_reminders":
            if not result or str(result) == reminders:
                continue
            reminders = str(result)
        elif row["proposals"]:
            continue
        # Never serialize the bound app instance. It includes unobserved state.
        row["events"].append(
            {
                "source": e.event_type.name,
                "app": e.app_name(),
                "function": function,
                "arguments": {
                    k: str(v) for k, v in e.get_args().items() if k != "self"
                },
                "result": str(result) if result is not None else None,
                "error": str(e.metadata.exception) if e.failed() else None,
            }
        )

    windows = []
    for tick in sorted(ticks):
        row = ticks[tick]
        if row["events"]:
            windows.append(row)
        elif row["proposals"]:
            if not windows:
                raise ValueError(
                    f"Missing observable context for {scenario.scenario_id}"
                )
            windows[-1]["proposals"].extend(row["proposals"])
    return {"scenario_id": scenario.scenario_id, "windows": windows}


def replay(scenario):
    from are.simulation.environment import EnvironmentConfig
    from are.simulation.notification_system import VerbosityLevel
    from are.simulation.types import EnvironmentType
    from pare.environment import StateAwareEnvironmentWrapper
    from pare.notification_system import PARENotificationSystem

    scenario.initialize()
    env = StateAwareEnvironmentWrapper(
        environment_type=EnvironmentType.CLI,
        config=EnvironmentConfig(
            oracle_mode=True,
            queue_based_loop=True,
            wait_for_user_input_timeout=None,
            time_increment_in_seconds=scenario.time_increment_in_seconds,
            start_time=scenario.start_time,
            exit_when_no_events=True,
        ),
        notification_system=PARENotificationSystem(verbosity_level=VerbosityLevel.HIGH),
    )
    try:
        env.run(scenario, wait_for_end=False)
        env.join()
        events = env.event_log.list_view()
        if scenario.validate(env).success is not True:
            raise ValueError(f"PARE validation failed for {scenario.scenario_id}")
        return project(scenario, events)
    finally:
        env.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output", type=Path, help="New directory for the full UserSense export"
    )
    args = parser.parse_args()
    os.environ["PARE_SCENARIOS_DIR"] = "benchmark"
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    from pare.benchmark.scenario_loader import (
        Split,
        get_splits_dir,
        load_scenario_ids_from_file,
        load_scenarios_by_split,
    )

    expected = load_scenario_ids_from_file(get_splits_dir() / "full.txt")
    rows = [replay(s) for s in load_scenarios_by_split(Split.FULL)]
    if [r["scenario_id"] for r in rows] != expected or len(set(expected)) != 143:
        raise ValueError("Expected all 143 distinct scenarios in full.txt order")
    args.output.mkdir(parents=True, mode=0o700)
    (args.output / "full.txt").write_text("\n".join(expected) + "\n")
    (args.output / "full.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows)
    )
    print(f"Exported {len(rows)} validated scenarios to {args.output}")


if __name__ == "__main__":
    main()
