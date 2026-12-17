"""Event-driven environment for always-on agent."""

from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager
from copy import deepcopy
from typing import Literal, TypedDict

from usersense.metrics.proactive_support import SupportEvaluator
from usersense.metrics.report import grade
from usersense.models.events import Activity
from usersense.models.replies import Action


class Observation(TypedDict):
    """Public next activity and the response to the preceding offer."""

    activity: dict | None
    feedback: Literal["Accept", "Reject"] | None


class UserSenseEnv(AbstractContextManager):
    """One step per scheduled decision. Only observations are public to the policy.

    Supply a sequence or a function that opens a fresh chronological stream on
    each reset. Large recordings and screenshots need not be cached in memory.
    """

    action_space = Action
    observation_space = Observation

    def __init__(
        self,
        case: dict,
        activities: Sequence[dict] | Callable[[], Iterable[dict]],
        *,
        max_steps: int | None = None,
    ):
        if not case["windows"]:
            raise ValueError("An episode needs at least one decision")
        if max_steps is not None and (type(max_steps) is not int or max_steps < 1):
            raise ValueError("max_steps must be a positive integer")
        if not callable(activities) and not isinstance(activities, Sequence):
            raise TypeError("Supply a sequence or a fresh activity iterator factory")
        self._case = case
        self._source = activities
        self._max_steps = max_steps
        self._stream = None
        self._obs = None
        self._rows = []

    def reset(self) -> tuple[Observation, dict]:
        """Restart at the first activity with no prior feedback or credit."""
        self.close()
        self._rows = []
        self._known_workflows = set()
        self._evaluator = SupportEvaluator(self._case)
        self._stream = iter(self._source() if callable(self._source) else self._source)
        self._obs = Observation(activity=self._advance(), feedback=None)
        return self.get_obs(), {}

    def _advance(self) -> dict | None:
        """Check alignment before exposing the next public activity."""
        try:
            event = next(self._stream, None)
            index = len(self._rows)
            if index == len(self._case["windows"]):
                if event is not None:
                    raise ValueError("Unexpected activity after final decision")
                return None
            if event is None:
                raise ValueError("Incomplete activity stream")
            activity = Activity.model_validate(event)
            expected = self._case["windows"][index]["event"]
            if (activity.id, activity.day) != (expected["id"], expected["day"]) or any(
                event["payload"].get(key) != expected["payload"][key]
                for key in ("start_ns", "end_ns")
            ):
                raise ValueError("Activity does not match the scheduled decision")
            return activity.model_dump(exclude_unset=True)
        except Exception:
            self.close()
            raise

    def get_obs(self) -> Observation:
        """Read the current observation without advancing or exposing private state."""
        if self._obs is None:
            raise RuntimeError("Call reset() before reading an observation")
        return deepcopy(self._obs)

    def step(self, action: dict) -> tuple[Observation, float | None, bool, bool, dict]:
        """Return observation, reward, terminated, truncated and private info.

        An explicit adapter output failure has no reward and invalidates the
        official total. Invalid actions and judge errors do not consume a step.
        """
        if self._obs is None or self._obs["activity"] is None:
            raise RuntimeError("Call reset() before stepping a new episode")
        act = Action.model_validate(action)
        known = self._known_workflows.copy()
        act.register_workflow(known)
        prediction = {
            "type": "prediction",
            "trigger_id": self._obs["activity"]["id"],
            **act.model_dump(exclude_unset=True),
        }
        row = self._evaluator.evaluate(prediction)
        self._known_workflows = known
        self._rows.append(row)
        terminated = len(self._rows) == len(self._case["windows"])
        truncated = not terminated and len(self._rows) == self._max_steps
        activity = None if truncated else self._advance()
        if terminated or truncated:
            self._close_stream()
        self._obs = Observation(activity=activity, feedback=row["feedback"])
        return (
            self.get_obs(),
            row["reward"],
            terminated,
            truncated,
            {"decision": deepcopy(row)},
        )

    def evaluate_task_performance(self) -> tuple[dict, dict]:
        """Verify recorded judgments offline and return private metrics and report."""
        return grade(self._case, deepcopy(self._rows))

    def _close_stream(self):
        if hasattr(self._stream, "close"):
            self._stream.close()
        self._stream = None

    def close(self):
        self._close_stream()
        self._obs = None

    def __exit__(self, *exc):
        self.close()
