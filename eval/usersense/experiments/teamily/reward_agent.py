"""Run one frozen reward-optimized user policy."""

import json
from pathlib import Path
import sys

from meta_agent import Personal, observer
from meta_policy import features, route


def active_channels(activity):
    return {
        e["payload"]["channel_id"]
        for e in activity["events"]
        if features(dict(supported_person=activity["supported_person"], events=[e]))[
            "engaged"
        ]
    }


def history(db, seq, channels, limit=40):
    """Last relevant messages across delivered windows, including bot resolutions."""
    result = []
    for (raw,) in db.execute(
        "SELECT payload FROM replay.trigger WHERE kind='activity' AND seq<? ORDER BY seq DESC",
        (seq,),
    ):
        for e in reversed(json.loads(raw)["payload"]["activity"]["events"]):
            m = e["payload"]
            text = m.get("text") or m.get("result_text") or m.get("request_text")
            if m["channel_id"] in channels and text:
                result.append(
                    [e["wall_time"], m["channel_id"], m.get("author"), text[:450]]
                )
                if len(result) == limit:
                    return result[::-1]
    return result[::-1]


class Optimized(Personal):
    def actions(self, current):
        if self.policy["person"] != current["supported_person"]:
            raise ValueError("Wrong persona")
        if not route(self.policy["gate"], current):
            return []
        self.channels = active_channels(current)
        return [[sorted(self.channels), self.policy["guide"]]] if self.channels else []

    def context(self, seq, app=None):
        ctx = super().context(seq, app)
        if ctx is not None and self.policy["recipe"]["retrieval"] == "channel":
            ctx["prior_chat"] = history(self.db, seq, self.channels)
        return ctx

    def instruction(self):
        recipe = self.policy["recipe"]
        return (
            super().instruction() + "\n" + recipe["intervene"] + "\n" + recipe["offer"]
        )


if __name__ == "__main__":
    Optimized.policy = json.loads(Path(sys.argv.pop(1)).read_text())
    observer.FREEHAND_POLICIES["baseline"] = Optimized
    observer.main()
