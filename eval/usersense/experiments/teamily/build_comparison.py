"""Build a private, offline comparison of the six Engineer E replays."""

import argparse
import json
from pathlib import Path
from replay import read, verify, cards

RUNS = [
    ("Original SQLite-freehand", "engineer-split-glpkz9os", "baseline", (-22, -16)),
    ("Previous optimized", "engineer-split-glpkz9os", "precision", (-16, -12)),
    ("Precision-focused", "engineer-general-y4b4u7vk", "transfer", (2, -2)),
    ("Thread-aware", "engineer-threads-yoxztwh9", "precision", (3, -1)),
    ("Evidence-based", "engineer-evidence-bntewboo", "precision", (8, 0)),
    ("Commitment-aware", "engineer-commit-nwkrdugn", "transfer", (9, 4)),
]
TITLES = [
    [
        "Wiki sync rollback",
        "Missing macOS animation",
        "Infrastructure cost review",
        "API performance fixes",
        "Unused API subscription",
        "Missing BugBuddy ticket",
        "Studio preview timeout",
        "Broken presentation files",
        "Test branch migration",
    ],
    [
        "Two approvals before merge",
        "E2B publish worker failure",
        "Database performance alert",
        "Paid tool usage and credits",
        "Cloud Run capacity",
        "30-day task history limit",
    ],
]


def build(root, split):
    phase = ["train", "test"][split]
    folder = root / RUNS[-1][1] / f"{phase}-transfer-1"
    case = read(folder / "case.json")
    opportunities = [
        dict(
            id=c["card"],
            title=title,
            issue=c["issue"],
            anchors=c["anchors"],
            goals=c["candidates"],
            criteria=c["rubric"].get("must_match"),
        )
        for c, title in zip(cards(case), TITLES[split], strict=True)
    ]
    windows = []
    for w in case["windows"]:
        key = w["event"]["id"].split("/")[-1]
        messages = []
        for event in w["observation"]["events"]:
            p = event["payload"]
            q = p.get("quoted") or {}
            messages.append(
                dict(
                    time=event["wall_time"][:19],
                    channel=p["channel_id"],
                    author=p.get("author") or p["type"],
                    quote=q.get("text"),
                    text=p.get("text")
                    or p.get("result_text")
                    or p.get("request_text")
                    or p.get("task_name")
                    or "[" + p["type"] + "]",
                )
            )
        windows.append(
            dict(
                id=int(key[2:]),
                messages=messages,
                anchors=[c["id"] for c in opportunities if key in c["anchors"]],
                offers=[],
            )
        )
    for name, run, policy, rewards in RUNS:
        full = not split and policy == "baseline"
        attempt = 2 if split and run == RUNS[0][1] else 1
        path = (
            root / "harbor-_0vho7hm/trial"
            if full
            else root / run / f"{phase}-{policy}-{attempt}"
        )
        if not verify(path, read(path / "case.json") if full else case):
            raise ValueError(f"Incomplete replay {path}")
        rows = read(path / "report.json")["windows"]
        if full:
            rows = rows[:93]
        if sum(r["reward"] for r in rows) != rewards[split]:
            raise ValueError(f"Unexpected reward for {name}")
        for w, r, point in zip(windows, rows, case["windows"], strict=True):
            if r["trigger_id"] != point["event"]["id"]:
                raise ValueError("Window mismatch")
            proposal = r["prediction"]["support"]
            if not proposal:
                w["offers"].append(None)
            else:
                w["offers"].append(
                    dict(
                        tasks=proposal[0]["tasks"],
                        reason=r["match"]["reason"],
                        card=r["match"]["card"],
                        reward=r["reward"],
                        urgency=proposal[0]["urgency"],
                    )
                )
    return dict(windows=windows, opps=opportunities)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    payload = dict(
        names=[r[0] for r in RUNS], splits=[build(args.logs, i) for i in range(2)]
    )
    template = Path(__file__).with_name("comparison.html").read_text()
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    with args.out.open("x", encoding="utf-8") as f:
        args.out.chmod(0o600)
        f.write(template.replace("__PAYLOAD__", data))


if __name__ == "__main__":
    main()
