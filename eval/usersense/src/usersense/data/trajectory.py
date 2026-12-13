"""Build one activity trigger per recorded support window."""

import base64
import json
import subprocess
from bisect import bisect_left
from decimal import Decimal
from itertools import groupby, islice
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


def support_window_points(raw, labels, persona, day):
    """Yield (public trigger, private reference) in recording order."""
    with labels.open() as stream:
        windows = [json.loads(line) for line in stream]
    # Membership is verifier-only. Adjacent windows can describe different cards.
    cards = {}
    opportunities = labels.with_name("opportunities.jsonl")
    if opportunities.is_file():
        with opportunities.open() as stream:
            for number, line in enumerate(stream, 1):
                for window_id in json.loads(line)["windows"]:
                    cards.setdefault(window_id, []).append(
                        f"{persona}/{day}/card-{number}"
                    )
    seen = set()
    for window in windows:
        window_id = window["window_id"]
        start, end = window["start_ns"], window["end_ns"]
        if type(start) is not int or type(end) is not int or not 0 <= start <= end:
            raise ValueError(f"Invalid support window times for {window_id}")
        if not isinstance(window_id, str) or not window_id or window_id in seen:
            raise ValueError(f"Missing or duplicate support window ID: {window_id!r}")
        seen.add(window_id)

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
        verdict = window.get("final_need_support")
        reference = None
        if verdict in ("yes", "no"):
            tasks = window.get("candidate_tasks", [])
            if not isinstance(tasks, list) or not all(
                isinstance(t, str) and t.strip() for t in tasks
            ):
                raise ValueError(f"Invalid candidate_tasks for window {window_id}")
            reference = {
                "trigger_id": trigger_id,
                "window_id": window_id,
                "source": "need_support_steps.final_need_support",
                "worth_raising": verdict == "yes",
                "candidate_tasks": tasks,
            }
            if verdict == "yes" and window_id in cards:
                reference["opportunity_ids"] = cards[window_id]
            if window.get("urgency") in ("now", "can_wait"):
                reference["urgency"] = window["urgency"]
        yield trigger, reference


def sample_day_excerpt(points, fraction, positive_fraction=None):
    """Choose a contiguous excerpt, breaking ties in favor of the earliest start."""
    points = list(points)
    size = ceil(len(points) * Decimal(str(fraction)))
    positives = [ref is not None and ref["worth_raising"] for _, ref in points]
    best_start = 0
    count = best_count = sum(positives[:size])
    if positive_fraction is not None:
        target = size * Decimal(str(positive_fraction))
        for end in range(size, len(points)):
            count += positives[end] - positives[end - size]
            if abs(count - target) < abs(best_count - target):
                best_start = end - size + 1
                best_count = count
    excerpt = points[best_start : best_start + size]
    return excerpt, {
        "available_windows": len(points),
        "selected_windows": size,
        "positive_windows": best_count,
        "first_trigger_id": excerpt[0][0]["id"] if excerpt else None,
        "last_trigger_id": excerpt[-1][0]["id"] if excerpt else None,
    }


def split_window_period(points, start_window, train_windows, test_windows):
    """Select a contiguous, causal within-day training and evaluation period."""
    if min(start_window, train_windows, test_windows) < 1:
        raise ValueError("Window position and counts must be positive")
    start = start_window - 1
    count = train_windows + test_windows
    selected = list(islice(points, start, start + count))
    if len(selected) != count:
        raise ValueError(
            f"Expected {count} windows from position {start + 1}, found {len(selected)}"
        )
    training, test = selected[:train_windows], selected[train_windows:]
    cutoff = training[-1][0]["payload"]["end_ns"]
    if any(
        event["payload"]["start_ns"] < cutoff or event["payload"]["end_ns"] == cutoff
        for event, _ in test
    ):
        raise ValueError(
            "The split crosses overlapping or simultaneous windows. Choose another split."
        )
    if not all(any(ref is not None for _, ref in part) for part in (training, test)):
        raise ValueError(
            "Both parts of the period need at least one labeled support window"
        )
    return training, test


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
