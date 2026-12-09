"""Score workflow identities with one maximum-weight matching per persona."""

import json
from collections import Counter, defaultdict
from heapq import heappop, heappush
from itertools import pairwise

import networkx as nx


def reviewed_intervals(path, days):
    intervals = {day: [] for day in days}
    with path.open() as stream:
        for line_number, line in enumerate(stream, 1):
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(
                    f"Expected a reviewed workflow object at {path}:{line_number}"
                )
            day = row.get("day")
            start, end = row.get("start_ns"), row.get("end_ns")
            workflow = row.get("workflow_id")
            if (
                not isinstance(day, str)
                or not day
                or type(start) is not int
                or type(end) is not int
                or not 0 <= start <= end
                or not isinstance(workflow, str)
                or not workflow.strip()
            ):
                raise ValueError(
                    f"Invalid reviewed workflow interval at {path}:{line_number}"
                )
            if day in intervals and start != end:
                intervals[day].append((start, end, workflow))
    for day, spans in intervals.items():
        spans.sort()
        if any(end > following[0] for (_, end, _), following in pairwise(spans)):
            raise ValueError(f"Reviewed workflow intervals overlap in {day}")
    return intervals


def published_intervals(path):
    with path.open() as stream:
        rows = sorted(map(json.loads, stream), key=lambda row: row["end_ns"])
    spans = [
        (row["start_ns"], row["end_ns"], i, row["workflow_id"])
        for i, row in enumerate(rows)
        if row.get("idle") is False
        and row.get("workflow_id")
        and row["start_ns"] < row["end_ns"]
    ]
    return list(assignment_intervals(spans))


def assignment_intervals(windows):
    """Partition predicted time, giving precedence to the earliest closing window."""
    starts = sorted(windows)
    boundaries = sorted({t for span in starts for t in span[:2]})
    active = []
    index = 0
    for start, end in pairwise(boundaries):
        while index < len(starts) and starts[index][0] <= start:
            _, close, order, workflow = starts[index]
            heappush(active, (close, order, workflow))
            index += 1
        while active and active[0][0] <= start:
            heappop(active)
        if active:
            yield start, end, active[0][2]


def day_overlap(windows, references):
    """Count each reviewed nanosecond once, including time without an assignment."""
    assignments = iter(assignment_intervals(windows))
    assignment = next(assignments, None)
    overlap = Counter()
    for start, end, reference in sorted(references):
        # Start the interval as unknown, then credit time covered by each prediction.
        overlap[None, reference] += end - start
        while assignment and assignment[0] < end:
            left, right, agent = assignment
            duration = min(end, right) - max(start, left)
            if duration > 0 and agent is not None:
                overlap[agent, reference] += duration
                overlap[None, reference] -= duration
            if right > end:
                break
            assignment = next(assignments, None)
    return overlap


def workflow_identity(events, predictions, references):
    windows = defaultdict(list)
    current = None
    for order, (event, pred) in enumerate(zip(events, predictions, strict=True)):
        if pred["trigger_id"] != event["id"]:
            raise ValueError("Workflow prediction refers to the wrong trigger")
        if "workflow" in pred:
            current = pred["workflow"]["id"] if pred["workflow"] is not None else None
        payload = event["payload"]
        if payload["start_ns"] < payload["end_ns"]:
            windows[event["day"]].append(
                (payload["start_ns"], payload["end_ns"], order, current)
            )

    overlap = Counter()
    for day, intervals in references.items():
        overlap.update(day_overlap(windows[day], intervals))
    graph = nx.Graph()
    for (agent, reference), duration in sorted(
        overlap.items(), key=lambda item: (item[0][0] or "", item[0][1])
    ):
        if agent is not None:
            graph.add_edge(("agent", agent), ("reference", reference), weight=duration)
    mapping = {}
    for left, right in nx.max_weight_matching(graph):
        agent, reference = (left, right) if left[0] == "agent" else (right, left)
        mapping[agent[1]] = reference[1]
    matched = sum(overlap[pair] for pair in mapping.items())
    eligible = overlap.total()
    return {
        "reward": matched / eligible if eligible else None,
        "matched_active_ns": matched,
        "reviewed_active_ns": eligible,
        "unknown_active_ns": sum(
            time for (agent, _), time in overlap.items() if agent is None
        ),
        "mapping": dict(sorted(mapping.items())),
    }


def period_references(points, reviewed, published):
    """Clip both sources of workflow labels to the selected activity period."""
    if not points:
        return {"reviewed": [], "published": []}
    start = min(event["payload"]["start_ns"] for event, _ in points)
    end = points[-1][0]["payload"]["end_ns"]

    def clip(intervals):
        return [
            (max(start, left), min(end, right), workflow)
            for left, right, workflow in intervals
            if max(start, left) < min(end, right)
        ]

    return {"reviewed": clip(reviewed), "published": clip(published)}


def daily_workflow_identity(events, predictions, day, reviewed, published):
    """Use one day-local ID mapping and preserve assignments carried across days."""
    score = workflow_identity(events, predictions, {day: reviewed or published})
    source = None
    if reviewed:
        source = "reviewed_workflows"
    elif published:
        source = "published_day"
        score["published_active_ns"] = score.pop("reviewed_active_ns")
    return {**score, "reference_source": source}
