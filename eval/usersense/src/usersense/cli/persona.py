"""Select recorded windows, replay one persona, and assemble its scores."""

import asyncio
import json
import sys
from functools import partial
from itertools import islice

from usersense.data.trajectory import (
    WindowImages,
    attach_screen,
    sample_day_excerpt,
    split_window_period,
    support_window_points,
)
from usersense.metrics.proactive_support import (
    proactive_support_metrics,
    score_proactive_support,
)
from usersense.metrics.task_match import semantic_matches
from usersense.metrics.workflow import (
    daily_workflow_identity,
    period_references,
    published_intervals,
    reviewed_intervals,
    workflow_identity,
)
from usersense.replay import (
    preference_feedback,
    replay,
)


def run_persona(args, persona):
    subject = args.data / persona
    days = [args.day or "day-1"]
    multi_day = args.all_days or args.all_personas
    recorded_days = sorted(
        (
            p.name
            for p in (subject / "simulation").glob("day-*")
            if p.is_dir() and p.name[4:].isdigit()
        ),
        key=lambda day: int(day[4:]),
    )
    if not recorded_days:
        # Single-day third-party bundles may use a named day.
        if multi_day or not (subject / "simulation" / days[0]).is_dir():
            raise ValueError(f"No recorded days under {subject / 'simulation'}")
        recorded_days = days
    training_day = recorded_days[0]
    if multi_day:
        days = recorded_days
    whole = args.all_windows or multi_day
    period = args.start_window is not None
    selected = []
    sampled_days = {}
    for day in days:
        raw = subject / "simulation" / day / "session/raw"
        labels = subject / "label" / day / "labels/need_support_steps.jsonl"
        points = support_window_points(raw, labels, persona, day)
        if period:
            training, test = split_window_period(
                points, args.start_window, args.train_windows, args.test_windows
            )
            for name, part in (("Training", training), ("Test", test)):
                print(
                    f"{name}: {part[0][0]['id']} through {part[-1][0]['id']} ({len(part)} windows)",
                    file=sys.stderr,
                )
            points = training + test
        elif args.replay_fraction < 1:
            target = args.support_positive_fraction if day != training_day else None
            points, sampled_days[day] = sample_day_excerpt(
                points, args.replay_fraction, target
            )
        elif not whole:
            point = args.point or 1
            points = islice(points, point - 1, point)
        for event, ref in points:
            if day in recorded_days and day[4:].isdigit():
                event["day_start_offset_ms"] = (
                    int(day[4:]) - int(training_day[4:])
                ) * 86_400_000
            selected.append((event, ref))
    if not selected:
        raise ValueError(
            f"No proactive support windows for this selection ({persona}/{days})"
        )
    review_path = args.workflow_reference or subject / "label/reviewed_workflows.jsonl"
    refs = None
    if (
        (whole or period)
        and not args.preview
        and (args.workflow_reference or review_path.is_file())
    ):
        refs = reviewed_intervals(review_path, days)
    modalities = (
        ["foreground", "screen"]
        if args.screen or args.window_images
        else ["foreground"]
    )

    image_day = images = None

    def with_media(event):
        nonlocal image_day, images
        if not (args.screen or args.window_images):
            return event
        event = {
            **event,
            "payload": {
                **event["payload"],
                "activity": event["payload"]["activity"].copy(),
            },
        }
        raw = subject / "simulation" / event["day"] / "session/raw"
        if args.window_images:
            if image_day != event["day"]:
                image_day = event["day"]
                images = WindowImages(raw)
            images.attach(event)
        else:
            attach_screen(raw, event)
        return event

    if args.reference:
        ref = json.loads(args.reference.read_text())
        if (
            not isinstance(ref, dict)
            or ref.get("trigger_id") != selected[0][0]["id"]
            or type(ref.get("worth_raising")) is not bool
        ):
            raise ValueError(
                "Support reference requires this trigger_id and boolean worth_raising"
            )
        if "candidate_tasks" in ref:
            tasks = ref["candidate_tasks"]
            if not isinstance(tasks, list) or not all(
                isinstance(t, str) and t.strip() for t in tasks
            ):
                raise ValueError(
                    "Reference candidate_tasks must be an array of nonempty strings"
                )
        ref = {**(selected[0][1] or {}), "source": "review_override", **ref}
        selected[0] = (selected[0][0], ref)
    # A later-day selection still needs the first day's activity and preference labels.
    warmup = []
    if not period and training_day not in days and (whole or not args.preview):
        warmup = list(
            support_window_points(
                subject / "simulation" / training_day / "session/raw",
                subject / "label" / training_day / "labels/need_support_steps.jsonl",
                persona,
                training_day,
            )
        )
    replay_points = warmup + selected
    if not period:
        training = [point for point in replay_points if point[0]["day"] == training_day]
    release_feedback = bool(whole or period or warmup)

    def activities():
        for i, (event, reference) in enumerate(replay_points):
            yield with_media(event)
            if release_feedback and i < len(training):
                if feedback := preference_feedback(event, reference):
                    yield feedback

    if args.preview:
        for event in activities():
            print(json.dumps(event, ensure_ascii=False))
        return None
    predictions, _ = asyncio.run(
        replay(args.agent, activities(), None, modalities, args.timeout)
    )
    judge = (
        partial(
            semantic_matches,
            args.task_judge_url,
            args.task_judge_model,
            timeout=args.timeout,
        )
        if args.task_judge_url
        else None
    )
    windows = [
        score_proactive_support(pred, ref, i < len(training), judge)
        for i, (pred, (_, ref)) in enumerate(
            zip(predictions[len(warmup) :], selected, strict=True), start=len(warmup)
        )
    ]
    support = {
        "training_day": days[0] if period else training_day,
        "task_match_method": "exact_then_semantic" if judge else "normalized_exact",
        "task_judge_model": args.task_judge_model,
        "feedback_examples": sum(ref is not None for _, ref in training)
        if release_feedback
        else 0,
        **proactive_support_metrics(windows),
    }
    if period:
        day = days[0]
        references = period_references(
            selected, (refs or {}).get(day, []), published_intervals(labels)
        )
        workflow = daily_workflow_identity(
            [e for e, _ in selected], predictions, day, **references
        )
        result = {
            "persona": persona,
            "days": days,
            "split": {
                "start_window": args.start_window,
                "train_windows": len(training),
                "test_windows": args.test_windows,
                "cutoff_ns": training[-1][0]["payload"]["end_ns"],
            },
            "windows": windows,
            "workflow_identity": {
                **workflow,
                "reference_available": workflow["reference_source"] is not None,
            },
        }
    elif whole:
        result = {"persona": persona, "days": days, "windows": windows}
        by_day = {}
        reviewed_for_score = dict(refs or {})
        for day in days:
            spans = (refs or {}).get(day) or []
            published = (
                []
                if spans and not sampled_days
                else published_intervals(
                    subject / "label" / day / "labels/need_support_steps.jsonl"
                )
            )
            if sampled_days:
                day_points = [point for point in selected if point[0]["day"] == day]
                clipped = period_references(day_points, spans, published)
                reviewed_for_score[day] = spans = clipped["reviewed"]
                published = clipped["published"]
            daily = daily_workflow_identity(
                [event for event, _ in replay_points],
                predictions,
                day,
                spans,
                published,
            )
            by_day[day] = daily
            if refs is None and len(days) == 1 and published:
                result["published_day_workflow_identity"] = {
                    k: v for k, v in daily.items() if k != "reference_source"
                }
        result["workflow_identity_by_day"] = by_day
        result["workflow_identity"] = {
            **workflow_identity(
                (e for e, _ in replay_points), predictions, reviewed_for_score
            ),
            "reference_available": refs is not None,
        }
        if sampled_days:
            result["sampling"] = {
                "replay_fraction": args.replay_fraction,
                "support_positive_fraction": args.support_positive_fraction,
                "by_day": sampled_days,
            }
    else:
        window = windows[0]
        scores = {
            "support_decision_correct": window.pop("support_decision_correct"),
        }
        result = {**window, "scores": scores}
    return {"profile": "+".join(modalities), "proactive_support": support, **result}
