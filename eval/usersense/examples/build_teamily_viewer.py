"""Create a private, offline HTML viewer from Teamily episode directories."""

import argparse
import json
from pathlib import Path


def read_lines(path):
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def load_episode(folder):
    index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    days = []
    for day in index["days"]:
        days.append(
            {
                "date": day["date"],
                "events": read_lines(folder / day["events"]),
                "windows": read_lines(folder / day["proactive_support_steps"]),
                "opps": read_lines(folder / day["proactive_opportunities"]),
            }
        )
    return {
        "name": index["supported_person"],
        "persona": index["persona"],
        "days": days,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "episodes", type=Path, help="Directory containing ep*/index.json"
    )
    parser.add_argument("--out", type=Path, default=Path("logs/usersense/teamily.html"))
    args = parser.parse_args()
    episodes = [
        load_episode(p.parent) for p in sorted(args.episodes.glob("*/index.json"))
    ]
    if not episodes:
        parser.error("No episodes found")
    template = (
        Path(__file__).with_name("teamily_viewer.html").read_text(encoding="utf-8")
    )
    data = json.dumps(episodes, ensure_ascii=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    args.out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with args.out.open("x", encoding="utf-8") as output:
        args.out.chmod(0o600)
        output.write(template.replace("/*EPISODES*/", data))
    print(args.out.resolve())


if __name__ == "__main__":
    main()
