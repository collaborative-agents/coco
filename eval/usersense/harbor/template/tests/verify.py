"""Verify the private replay journal. Model judgments are made at decision time."""

import json
from pathlib import Path

from usersense.metrics.report import grade
from usersense.models.replies import AdapterError


def verify(case_path, transcript, output):
    case = json.loads(case_path.read_text())
    try:
        with transcript.open() as stream:
            rewards, report = grade(case, list(map(json.loads, stream)))
    except (OSError, ValueError, KeyError, TypeError, AdapterError) as exc:
        rewards, report = {"completed": 0}, {"error": str(exc)}
    output.mkdir(parents=True, exist_ok=True)
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    (output / "reward.json").write_text(json.dumps(rewards) + "\n")


if __name__ == "__main__":
    verify(
        Path("/tests/case.json"), Path("/trial/decisions.jsonl"), Path("/logs/verifier")
    )
