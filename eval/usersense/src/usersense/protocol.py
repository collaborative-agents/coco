"""Translate the v2 start/ready handshake and event batches to environment steps."""

import json

from usersense.data.benchmarks import BENCHMARKS, OSWORLD
from usersense.env import UserSenseEnv
from usersense.models.events import Start
from usersense.models.replies import AdapterError, Prediction, Ready, validate_reply


def start_event(profile):
    modalities = ["foreground"] if profile == "foreground" else ["foreground", "screen"]
    if profile.startswith(OSWORLD + "+"):
        modalities = [OSWORLD, "screen"]
    elif profile == "teamily" or profile in BENCHMARKS:
        modalities = [profile]
    return {"type": "start", "version": 2, "id": "start-1", "modalities": modalities}


def recorded_activities(path, profile):
    """Reopen a prepared task lazily for each episode."""
    with path.open() as stream:
        start = Start.model_validate_json(stream.readline())
        if start.model_dump() != start_event(profile):
            raise ValueError("Invalid task start")
        yield from map(json.loads, stream)


def preference_feedback(event, verdict):
    """Only the identity of the preceding offer and its binary verdict are public."""
    tid = event["id"]
    return {
        "type": "trigger",
        "kind": "preference_feedback",
        "source": "evaluator",
        "id": tid + "/feedback",
        "day": event["day"],
        "day_start_offset_ms": event["day_start_offset_ms"],
        "at_ms": event["at_ms"],
        "payload": {
            "examples": [{"id": tid, "trigger_ids": [tid], "feedback": verdict}]
        },
    }


class AgentSession:
    """One transport session per rollout. Expose only public events to the worker."""

    def __init__(self, env: UserSenseEnv, profile, journal=None):
        self.env = env
        self.journal = journal
        self.pending = start_event(profile)
        self.batch = [self.pending]

    def current(self):
        return {"events": self.batch, "done": self.pending is None}

    def submit(self, reply):
        event = self.pending
        if event is None:
            raise AdapterError("invalid_output", "Replay is complete")
        batch = []
        if event["type"] == "start":
            validate_reply(event["id"], reply, Ready)
            obs, _ = self.env.reset()
        else:
            pred = validate_reply(event["id"], reply, Prediction)
            action = pred.model_dump(exclude_unset=True, exclude={"type", "trigger_id"})
            obs, _, _, _, info = self.env.step(action)
            if self.journal is not None:
                print(json.dumps(info["decision"]), file=self.journal, flush=True)
            if obs["feedback"]:
                batch.append(preference_feedback(event, obs["feedback"]))
        self.pending = obs["activity"]
        if self.pending is not None:
            batch.append(self.pending)
        self.batch = batch
        return self.current()
