"""Build one activity trigger per recorded support window."""

import base64
import json
import subprocess
from bisect import bisect_left
from decimal import Decimal
from itertools import groupby
from math import ceil

import pyarrow.parquet as pq


def foreground_samples(raw):
    path = raw / "foreground_timeline.jsonl.zst"
    if path.is_file():
        lines = subprocess.check_output(["zstd", "-dc", str(path)]).splitlines()
    elif path.with_suffix("").is_file():
        lines = path.with_suffix("").read_bytes().splitlines()
    else:
        raise FileNotFoundError(
            f"Missing foreground journal under {raw}. Check --data and the mount."
        )
    last_ns = -1
    latest = None
    for line in lines:
        row = json.loads(line, parse_float=Decimal)
        time_ns = Decimal(row["monotonic_elapsed_seconds"]) * 1_000_000_000
        if time_ns < last_ns or time_ns < 0:
            raise ValueError("Foreground samples must be chronological")
        last_ns = time_ns
        focused = (row.get("focused") or {}) if row["status"] == "observed" else {}
        focus = {key: focused.get(key) for key in ("app", "window_id", "title")}
        if focus != latest:
            yield time_ns, focus
            latest = focus


def support_window_points(raw, windows, persona, day):
    """Emit public activity only. The evaluator owns the opportunity catalog."""
    samples = list(foreground_samples(raw))
    times = [time for time, _ in samples]
    # Windows that close together replay in recording order.
    for window in sorted(windows, key=lambda w: w["end_ns"]):
        window_id = window["window_id"]
        start, end = window["start_ns"], window["end_ns"]
        first, stop = bisect_left(times, start), bisect_left(times, end)
        latest = (
            samples[stop - 1][1]
            if stop
            else {"app": None, "window_id": None, "title": None}
        )
        changes = [{"at_ns": int(time), **focus} for time, focus in samples[first:stop]]
        trigger_id = f"{persona}/{day}/{window_id}"
        trigger = {
            "type": "trigger",
            "kind": "activity",
            "source": "desktop",
            "id": trigger_id,
            "day": day,
            "day_start_offset_ms": 0,
            "at_ms": (end + 999_999) // 1_000_000,
            "payload": {
                "boundary": "support_window",
                "start_ms": start // 1_000_000,
                "start_ns": start,
                "end_ns": end,
                "activity": {**latest, "foreground_changes": changes},
            },
        }
        yield trigger


def attach_screen(raw, trigger):
    # A frame is visible only if its latest possible capture time precedes the close.
    cutoff_ns = trigger["payload"]["end_ns"]
    frames = pq.ParquetFile(raw / "video_frames.parquet")
    latest = None
    for batch in frames.iter_batches(
        columns=["valid", "frame_index", "session_time_upper_ns"]
    ):
        for row in batch.to_pylist():
            upper = row["session_time_upper_ns"]
            if row["valid"] and upper is not None and upper < cutoff_ns:
                candidate = (upper, row["frame_index"])
                if latest is None or candidate > latest:
                    latest = candidate
    if latest is None:
        trigger["payload"]["activity"]["screen"] = None
        return
    _, index = latest
    jpg = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(raw / "video.mp4"),
            "-map",
            "0:v:0",
            "-vf",
            f"select=eq(n\\,{index}),scale='min(1280,iw)':-2",
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-c:v",
            "mjpeg",
            "pipe:1",
        ]
    )
    if not jpg:
        raise ValueError(f"Could not decode frame {index}")
    trigger["payload"]["activity"]["screen"] = {
        "frame_index": index,
        "jpeg_base64": base64.b64encode(jpg).decode("ascii"),
    }


class WindowImages:
    """Read the frame index once and sample within the current activity window."""

    def __init__(self, raw):
        self.video = raw / "video.mp4"
        self.frames = []
        columns = [
            "valid",
            "session_time_lower_ns",
            "session_time_upper_ns",
            "session_time_estimate_ns",
            "frame_index",
            "pts_ns",
        ]
        for batch in pq.ParquetFile(raw / "video_frames.parquet").iter_batches(
            columns=columns
        ):
            for row in batch.to_pylist():
                if row["valid"] and all(row[k] is not None for k in columns[1:]):
                    self.frames.append(tuple(row[k] for k in columns[1:]))
        self.frames.sort()

    def select_frames(self, candidates):
        """Keep a baseline and the two strongest Coco-style RGB MSE transitions."""
        if len(candidates) < 2:
            return candidates
        ordered = sorted(candidates, key=lambda frame: frame[1])
        _, first_index, first_pts = ordered[0]
        end = ordered[-1][1] - first_index + 1
        filters = [f"trim=end_frame={end}"]
        if end != len(ordered):
            # Ignore invalid frames and frames whose capture uncertainty crosses a boundary.
            offsets = (index - first_index for _, index, _ in ordered)
            ranges = []
            for _, group in groupby(
                enumerate(offsets), key=lambda pair: pair[1] - pair[0]
            ):
                values = [offset for _, offset in group]
                ranges.append(f"between(n,{values[0]},{values[-1]})")
            filters.append("select='" + "+".join(ranges) + "'")
        # Compare adjacent eligible RGB frames at native resolution in a single decode.
        filters.append("format=gbrp,split[previous][current]")
        graph = ",".join(filters) + (
            ";[previous]setpts=N/FRAME_RATE/TB[before];[current]trim=start_frame=1,setpts=N/FRAME_RATE/TB[after]"
            ";[after][before]psnr=stats_file=-:shortest=1"
        )
        stats = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-ss",
                f"{first_pts // 1000}us",
                "-i",
                str(self.video),
                "-filter_complex",
                "[0:v:0]" + graph,
                "-an",
                "-fps_mode",
                "passthrough",
                "-f",
                "null",
                "-",
            ],
            text=True,
        )
        changes = []
        for frame, line in zip(ordered[1:], stats.splitlines(), strict=True):
            fields = dict(field.split(":") for field in line.split())
            # Coco's calc_diff_scores sums channel MSEs and normalizes by pixel count.
            score = sum(float(fields[key]) for key in ("mse_r", "mse_g", "mse_b"))
            if score >= 8000:
                changes.append((score, frame))
        strongest = sorted(changes, key=lambda change: -change[0])[:2]
        return sorted([ordered[0], *(frame for _, frame in strongest)])

    def attach(self, event):
        payload = event["payload"]
        start, end = payload["start_ns"], payload["end_ns"]
        first = bisect_left(self.frames, (start,))
        stop = bisect_left(self.frames, (end,))
        candidates = sorted(
            (estimate, index, pts)
            for _, upper, estimate, index, pts in self.frames[first:stop]
            if upper < end
        )
        screens = []
        for timestamp, index, pts in self.select_frames(candidates):
            jpeg = subprocess.check_output(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-ss",
                    f"{pts // 1000}us",
                    "-i",
                    str(self.video),
                    "-map",
                    "0:v:0",
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale='min(1280,iw)':-2",
                    "-f",
                    "image2pipe",
                    "-c:v",
                    "mjpeg",
                    "pipe:1",
                ]
            )
            if not jpeg:
                raise ValueError(f"Could not decode frame {index} for {event['id']}")
            screens.append(
                {
                    "frame_index": index,
                    "session_time_ns": timestamp,
                    "jpeg_base64": base64.b64encode(jpeg).decode("ascii"),
                }
            )
        payload["activity"]["screens"] = screens


def recording_root(subject):
    return subject / ("recording" if (subject / "recording").is_dir() else "simulation")


def prepare(
    subject,
    day=None,
    *,
    start_window=1,
    count=None,
    fraction=1,
    profile="foreground",
    workflow_reference=None,
    task_judge=None,
):
    """Select one episode. Only the returned events may be delivered to an agent."""
    from usersense.data.opportunities import build_cards
    from usersense.metrics.workflow import (
        period_references,
        published_intervals,
        reviewed_intervals,
    )

    if task_judge is not None:
        model = task_judge.get("model")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("A configured task judge requires a model")
    if start_window < 1 or (count is not None and count < 1) or not 0 < fraction <= 1:
        raise ValueError("Invalid window selection")
    if not day and (count is not None or start_window != 1):
        raise ValueError("Choose a day for a window slice")
    root = recording_root(subject)
    days = sorted(
        (p.name for p in root.glob("day-*") if p.is_dir() and p.name[4:].isdigit()),
        key=lambda d: int(d[4:]),
    )
    if not days or (day and day not in days):
        raise ValueError(f"No matching recording for {subject.name}")
    origin = int(days[0][4:])
    days = [day] if day else days
    review_path = workflow_reference or subject / "label/reviewed_workflows.jsonl"
    reviewed = (
        reviewed_intervals(review_path, days)
        if workflow_reference or review_path.is_file()
        else {}
    )
    case = {
        "persona": subject.name,
        "profile": profile,
        "days": {},
        "windows": [],
        "reviewed_reference_available": review_path.is_file(),
        "task_judge": task_judge,
    }
    events = []
    for name in days:
        labels = subject / "label" / name / "labels"
        path = labels / "need_support_steps.jsonl"
        windows, cards = build_cards(labels)
        points = list(
            support_window_points(
                root / name / "session/raw", windows.values(), subject.name, name
            )
        )
        start = start_window - 1
        size = (
            count
            if count is not None
            else ceil((len(points) - start) * Decimal(str(fraction)))
        )
        points = points[start : start + size]
        if not points or len(points) != size:
            raise ValueError(f"Invalid window range in {subject.name}/{name}")
        keys = set()
        for event in points:
            event["day_start_offset_ms"] = (int(name[4:]) - origin) * 86_400_000
            key = event["id"].rsplit("/", 1)[1]
            keys.add(key)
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
                    "observation": (windows[key].get("llm") or {}).get("observation")
                    or event["payload"]["activity"].copy(),
                }
            )
        catalog = []
        for card in cards:
            anchors = [k for k in card["anchors"] if k in keys]
            if anchors:
                if not card["candidates"]:
                    raise ValueError(f"No candidates for {anchors}")
                catalog.append({**card, "anchors": anchors, "card": len(catalog) + 1})
        case["days"][name] = {
            **period_references(
                points, reviewed.get(name, []), published_intervals(path)
            ),
            "cards": catalog,
        }
    return case, events


def with_media(subject, events, profile):
    images = None
    previous = None
    for event in events:
        raw = recording_root(subject) / event["day"] / "session/raw"
        if profile != "foreground":
            event = {
                **event,
                "payload": {
                    **event["payload"],
                    "activity": event["payload"]["activity"].copy(),
                },
            }
            if profile == "foreground+screen":
                if previous != event["day"]:
                    images = WindowImages(raw)
                    previous = event["day"]
                images.attach(event)
            else:
                attach_screen(raw, event)
        yield event
