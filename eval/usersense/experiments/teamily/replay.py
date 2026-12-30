"""Chronological Teamily splits and isolated, verified UserSense trials."""

import hashlib
import json
import sys
import traceback
from copy import deepcopy

from usersense.cli.persona import run_trial
from usersense.data.episode import prepare
from usersense.metrics.report import grade


def read(path):
    return json.loads(path.read_text())


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def subset(case, events, indices):
    if not indices:
        raise ValueError("Empty split")
    stream = [deepcopy(events[i]) for i in indices]
    windows = [deepcopy(case["windows"][i]) for i in indices]
    snapshot = events[0]["payload"]["activity"]["snapshot"]
    stream[0]["payload"]["activity"]["snapshot"] = snapshot
    windows[0]["observation"]["snapshot"] = snapshot
    keys = {e["id"].rsplit("/", 1)[1] for e in stream}
    days = {e["day"]: dict(reviewed=[], published=[], cards=[]) for e in stream}
    number = 0
    for day in days:
        for c in case["days"][day]["cards"]:
            if not keys.intersection(c["anchors"]):
                continue
            if not keys.issuperset(c["anchors"]):
                raise ValueError("Opportunity straddles split")
            number += 1
            rules = [
                r for r in c["rubric"]["constraints"] if r["from_window_id"] in keys
            ]
            days[day]["cards"].append(
                dict(c, card=number, rubric=dict(c["rubric"], constraints=rules))
            )
    return dict(case, windows=windows, days=days), stream


def cards(case):
    return [c for d in case["days"].values() for c in d["cards"]]


def split_all(data, cutoff, judge):
    pairs, manifest = {}, {}
    seen = [{"events": set(), "opportunities": set()} for _ in range(2)]
    for index in sorted(data.glob("*/index.json")):
        folder = index.parent
        case, events = prepare(folder, dataset="teamily", task_judge=judge)
        pos = sum(e["payload"]["end_ns"] <= cutoff for e in events)
        if pos < len(events) and events[pos]["payload"]["start_ns"] < cutoff:
            raise ValueError("Choose a boundary between complete windows")
        pairs[folder.name] = (
            subset(case, events, range(pos)),
            subset(case, events, range(pos, len(events))),
        )
        manifest[folder.name] = []
        for (part, stream), group in zip(pairs[folder.name], seen, strict=True):
            ids = [
                m["event_id"]
                for e in stream
                for m in e["payload"]["activity"]["events"]
            ]
            shared = [c["shared_opportunity_id"] for c in cards(part)]
            if not all(shared):
                raise ValueError("Shared opportunity IDs are required")
            group["events"].update(ids)
            group["opportunities"].update(shared)
            manifest[folder.name].append(
                dict(
                    first=stream[0]["id"],
                    last=stream[-1]["id"],
                    windows=len(stream),
                    events=len(ids),
                    cards=len(shared),
                )
            )
    if len(pairs) < 2:
        raise ValueError("Need at least two personas")
    for key in seen[0]:
        if seen[0][key] & seen[1][key]:
            raise ValueError(f"Cross-split overlap in {key}")
    return pairs, dict(
        cutoff_ns=cutoff,
        subjects=manifest,
        distinct=[{k: len(v) for k, v in g.items()} for g in seen],
    )


def verify(folder, case):
    rows = [
        json.loads(line)
        for line in (folder / "decisions.jsonl").read_text().splitlines()
    ]
    rewards, report = grade(case, rows)
    if (
        case != read(folder / "case.json")
        or rewards != read(folder / "reward.json")
        or report != read(folder / "report.json")
    ):
        raise ValueError(f"Ledger mismatch in {folder}")
    if not rewards["completed"]:
        return None
    m = report["proactive_support"]
    return dict(
        folder=str(folder.resolve()),
        windows=len(rows),
        reward=m["reward"],
        offers=m["offers"],
        accepted=m["counts"].get("accepted", 0),
        opportunities=m["opportunities"],
        counts=m["counts"],
    )


def trial(root, pair, command, retries=1):
    """Reuse verified trials on resume. Never select by score within a trial."""
    case, stream = pair
    root.mkdir(parents=True, exist_ok=True)
    for attempt in range(1, retries + 2):
        folder = root / str(attempt)
        if not folder.exists():
            try:
                run_trial(
                    case,
                    lambda: iter(stream),
                    [
                        sys.executable,
                        *map(str, command),
                        "--freehand-total-queries",
                        str(2 * len(stream)),
                    ],
                    3600,
                    folder,
                    True,
                )
            except Exception:
                traceback.print_exc()
                continue
        if (folder / "report.json").exists():
            result = verify(folder, case)
            if result is not None:
                save(root / "result.json", result)
                print(root.parent.name, root.name, "verified", flush=True)
                return result
    raise RuntimeError(f"No valid completion for {root}")
