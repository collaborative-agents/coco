"""System One choice router for the UserSense Harbor replay."""

import base64
import json
import os
import sqlite3
import sys
from contextlib import closing
from io import BytesIO
from pathlib import Path
from time import monotonic, sleep

import httpx
from PIL import Image, ImageDraw, ImageFont
from sqlite_observer import DecisionTrace


def contact_sheet(frames):
    """Stack the selected frames in replay order, with a caption outside each image."""
    tiles = []
    for frame in frames:
        jpeg = base64.b64decode(frame["jpeg_base64"], validate=True)
        with Image.open(BytesIO(jpeg)) as image:
            image.thumbnail((960, 600), Image.Resampling.LANCZOS)
            tile = image.convert("RGB")
        caption = f"Frame {frame['frame_index']}"
        if "session_time_ns" in frame:
            caption += f"  |  {frame['session_time_ns'] / 1e9:.3f} s into session"
        tiles.append((tile, caption))
    caption_height = 32
    sheet = Image.new(
        "RGB",
        (
            max(tile.width for tile, _ in tiles),
            sum(tile.height + caption_height for tile, _ in tiles),
        ),
        "#202020",
    )
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=19)
    y = 0
    for tile, caption in tiles:
        draw.text((8, y + 4), caption, fill="white", font=font)
        y += caption_height
        sheet.paste(tile, (0, y))
        y += tile.height
    output = BytesIO()
    sheet.save(output, format="JPEG", quality=88)
    return output.getvalue()


def predict(event, replay, client, endpoint, model, trace):
    tid = event["id"]
    activity = event["payload"]["activity"].copy()
    single = activity.pop("screen", None)
    frames = activity.pop("screens", []) or ([single] if single else [])
    app = activity.get("app")
    rows = replay.execute(
        """
        SELECT DISTINCT f.label, release.seq FROM feedback f
        JOIN feedback_trigger link USING(release_id,example_id)
        JOIN trigger source ON source.id=link.trigger_id
        JOIN trigger release ON release.id=f.release_id
        WHERE release.seq < (SELECT seq FROM trigger WHERE id=?)
          AND json_extract(source.payload,'$.payload.activity.app') IS ?
        ORDER BY release.seq DESC, f.example_id DESC LIMIT 8
        """,
        (tid, app),
    )
    labels = [json.loads(row[0]) for row in rows]
    tasks = list(
        dict.fromkeys(
            task
            for label in labels
            if label["worth_raising"]
            for task in label.get("candidate_tasks", [])
        )
    )[:8]
    tasks.append(f"Summarize the current work in {app or 'the foreground application'}")
    options = {f"task_{i}": task for i, task in enumerate(tasks)}
    state = {"activity": activity, "released_examples": labels}
    sheet = contact_sheet(frames) if frames else None
    request = {
        "model": model,
        "state": {
            **state,
            "image": "data:image/jpeg;base64,"
            + base64.b64encode(sheet).decode("ascii"),
        }
        if sheet
        else json.dumps(state, ensure_ascii=False),
        "questions": {
            "route": {
                "type": "choice",
                "instructions": "Which action fits this window and the user's released preferences?",
                "criteria": {
                    "silent": "Assistance is unnecessary or there is insufficient evidence to interrupt.",
                    "now": "A concrete offer of assistance would help the user immediately.",
                    "can_wait": "A concrete offer would help, but it can wait.",
                },
            },
            "task": {
                "type": "choice",
                "instructions": "If offering help, which task best fits the current work?",
                "criteria": options,
            },
        },
    }
    # A singleton task needs no model decision.
    if len(options) == 1:
        del request["questions"]["task"]
    for attempt in range(3):
        if sheet:
            # Keep the exact JPEG once in the trace image table, including across retries.
            trace.record(
                tid,
                "model_request",
                {**request, "state": state},
                [sheet],
            )
        else:
            trace.record(tid, "model_request", request)
        try:
            response = client.post(endpoint, json=request)
            trace.record(
                tid,
                "model_response",
                {"status": response.status_code, "body": response.text},
            )
            if response.status_code == 422:
                try:
                    body = response.json()
                except ValueError:
                    body = {}
                detail = body.get("detail") if isinstance(body, dict) else None
                reason = (
                    detail[:300]
                    if isinstance(detail, str)
                    else "see model_response in trace.sqlite"
                )
                raise ValueError(f"OpenJEV rejected window {tid} (HTTP 422): {reason}")
            response.raise_for_status()
            break
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            trace.record(tid, "model_error", {"error": str(exc)})
            if isinstance(
                exc, httpx.HTTPStatusError
            ) and exc.response.status_code not in (429, 500, 502, 503, 504):
                raise
            if attempt == 2:
                raise
            sleep(2**attempt)
    answers = response.json()["answers"]
    choices = {}
    for name, question in request["questions"].items():
        choice = answers[name]["choice"]
        if choice not in question["criteria"]:
            raise ValueError(
                f"OpenJEV returned unknown {name} choice {choice!r} for {tid}"
            )
        choices[name] = choice
    route = choices["route"]
    support = (
        []
        if route == "silent"
        else [{"urgency": route, "tasks": [options[choices.get("task", "task_0")]]}]
    )
    reply = {
        "type": "prediction",
        "trigger_id": tid,
        "workflow": {"id": app, "goal": f"Work in {app}"} if app else None,
        "support": support,
    }
    trace.record(tid, "prediction", reply)
    return reply


def main():
    directory = Path(os.environ["USERSENSE_TRIAL_DIR"])
    endpoint = os.environ["HOSTED_VLLM_API_BASE"]
    model = os.environ["OBSERVER_MODEL"]
    headers = {"Authorization": "Bearer " + os.environ["HOSTED_VLLM_API_KEY"]}
    trace = DecisionTrace(directory / "trace.sqlite")
    with (
        closing(trace.db),
        closing(
            sqlite3.connect(
                (directory / "replay.sqlite").as_uri() + "?mode=ro", uri=True
            )
        ) as replay,
        httpx.Client(headers=headers, timeout=60) as client,
    ):
        started = monotonic()
        completed = 0
        total = os.environ.get("USERSENSE_TOTAL_WINDOWS")
        for line in sys.stdin:
            event = json.loads(line)
            if event["type"] == "start":
                reply = {"type": "ready", "in_reply_to": event["id"]}
            elif event["kind"] == "preference_feedback":
                continue
            elif event["kind"] == "activity":
                position = f"{completed + 1}/{total}" if total else str(completed + 1)
                print(
                    f"Processing window {position} | {event['id']}",
                    file=sys.stderr,
                    flush=True,
                )
                window_started = monotonic()
                reply = predict(event, replay, client, endpoint, model, trace)
            else:
                raise ValueError(f"Unsupported Harbor event {event.get('kind')}")
            print(json.dumps(reply), flush=True)
            if reply["type"] == "prediction":
                completed += 1
                now = monotonic()
                print(
                    f"Window {position} complete | {event['id']} | "
                    f"{now - window_started:.1f}s this window | "
                    f"{(now - started) / 60:.1f} min elapsed",
                    file=sys.stderr,
                    flush=True,
                )


if __name__ == "__main__":
    main()
