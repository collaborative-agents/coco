"""Window replay adapter for Coco's everyday-support pipeline."""

import argparse
import base64
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout
from functools import partial
from pathlib import Path
from time import monotonic
from types import SimpleNamespace

from dotenv import load_dotenv
from external_api.llm import prompt_to_text_with_metrics
from personalization.memory.prompts import MEMORY_BLOCK
from proactive_tutor import instant_suggestion as instant
from proactive_tutor.agents.tutor import TutorAgent
from sensing import segment_processor
from sensing.progress_detector import ProgressDetector


def read_object(raw):
    value = json.loads(segment_processor._extract_json_block(raw) or raw)
    if not isinstance(value, dict):
        raise ValueError("Coco model returned a non-object")
    return value


def request_object(trigger_id, stage, prompt, complete):
    request = prompt
    for attempt in range(1, 4):
        raw, _ = complete(request)
        try:
            return raw, read_object(raw)
        except ValueError as exc:
            if attempt == 3:
                raise ValueError(
                    f"{trigger_id} {stage} returned invalid JSON after {attempt} attempts: {exc}"
                ) from exc
            print(
                f"{trigger_id} {stage} returned invalid JSON ({exc}); retrying ({attempt + 1}/3)",
                file=sys.stderr,
                flush=True,
            )
            request = (
                prompt
                + "\nReturn one complete JSON object. Use double quotes around keys "
                "and strings, with no comments, trailing commas, or surrounding prose."
            )


def request_suggestion_title(trigger_id, prompt, complete):
    """The replay scores the proposed task title, even if the UI card is incomplete."""
    request = prompt + "\nUse the card title to name the concrete task you propose."
    for attempt in range(1, 4):
        raw, _ = complete(request)
        try:
            return instant._parse_instant_suggestion(raw)["title"]
        except ValueError as exc:
            # A missing body/prompt prevents UI rendering but the task can still be scored.
            title = instant._strip_xml_artifacts(
                instant._xml_tag("title", raw or "") or ""
            )
            if title:
                print(
                    f"{trigger_id}: using suggestion title from incomplete card ({exc})",
                    file=sys.stderr,
                    flush=True,
                )
                return title
            if attempt == 3:
                raise ValueError(
                    f"{trigger_id}: no usable suggestion after 3 attempts"
                ) from exc
            print(
                f"{trigger_id}: invalid suggestion ({exc}), retry {attempt}/2",
                file=sys.stderr,
                flush=True,
            )
            request = (
                prompt
                + "\nReturn a complete XML card with a concrete <title> and the required <body> for content or <prompt> for delegate."
            )


class CocoBaseline:
    def __init__(self):
        self.workflows = {}
        self.reactions = []
        self.offers = {}
        self.preference_memory = ""
        self.current_workflow = None
        self.model = os.environ.get("OBSERVER_MODEL")
        if not self.model:
            raise ValueError("Set OBSERVER_MODEL or pass --env-file .env")
        self.tutor_model = os.environ.get("TUTOR_MODEL") or self.model

    def learn_preferences(self, event):
        for example in event["payload"]["examples"]:
            goal = self.offers.pop(example["id"])
            self.reactions.append({"goal": goal, "feedback": example["feedback"]})
        self.preference_memory = "Previous offers and user responses: " + json.dumps(
            self.reactions[-24:]
        )

    def predict(self, trigger):
        activity = trigger["payload"]["activity"].copy()
        single_screen = activity.pop("screen", None)
        screens = activity.pop("screens", []) or (
            [single_screen] if single_screen else []
        )
        self.context = json.dumps(activity, ensure_ascii=False)
        with tempfile.TemporaryDirectory() as folder:
            images = []
            captions = []
            for number, screen in enumerate(screens, 1):
                image = Path(folder) / f"screen-{number}.jpg"
                if "session_time_ns" in screen:
                    seconds = screen["session_time_ns"] / 1e9
                    captions.append(
                        f"Screenshot {number}: {seconds:.3f}s into the session"
                    )
                image.write_bytes(
                    base64.b64decode(screen["jpeg_base64"], validate=True)
                )
                images.append(str(image))
            if captions:
                self.context += (
                    "\n<screenshots>\n" + "\n".join(captions) + "\n</screenshots>"
                )
            raw, observation = request_object(
                trigger["id"],
                "observer",
                json.dumps(
                    {
                        "known_workflows": self.workflows,
                        "previous_workflow_id": self.current_workflow,
                        "day": trigger["day"],
                    }
                )
                + "\n<recorded_activity>\n"
                + self.context
                + "\n</recorded_activity>",
                partial(
                    segment_processor._observe,
                    image_paths=images,
                    system_prompt=segment_processor._OBSERVER_PROMPT
                    + "\nFor this replay also return a workflow field in the JSON. "
                    "The recorded_activity block is observed desktop evidence even when "
                    "there is no screenshot. A named document or meeting supports a "
                    "coarse goal such as working on that document or participating "
                    "in that meeting. Assign the window that just closed. When it continues or resumes "
                    'a known goal, include "workflow":{"id":"existing ID"}. For a different goal '
                    'include "workflow":{"id":"unused ID","goal":"short description"}. '
                    'Keep each ID tied to its original goal. Use "workflow":null when '
                    "the activity gives no identifiable goal.",
                    model=self.model,
                ),
            )
            workflow = observation.get("workflow")
            # UserSense carries an omitted assignment forward. Explicit null clears it.
            if "workflow" not in observation and self.current_workflow is not None:
                workflow = {"id": self.current_workflow}
            if workflow is not None:
                workflow_id = workflow.get("id") if isinstance(workflow, dict) else None
                if not isinstance(workflow_id, str) or not workflow_id.strip():
                    raise ValueError("Observer returned an invalid workflow assignment")
                if workflow_id not in self.workflows:
                    goal = workflow.get("goal")
                    if not isinstance(goal, str) or not goal.strip():
                        raise ValueError("Observer must give a new workflow a goal")
                    self.workflows[workflow_id] = goal
                workflow = {"id": workflow_id, "goal": self.workflows[workflow_id]}
            self.current_workflow = workflow["id"] if workflow else None
            task = observation.get(
                "current_task"
            ) or segment_processor._extract_task_label(raw)
            self.context += "\n" + raw
            detector = ProgressDetector(
                SimpleNamespace(_observer_model=self.model), None, None
            )
            prompt = detector._build_judge_user_prompt(
                task or "", [], [], trigger["at_ms"] / 1000, fresh_obs=self.context
            )
            if self.preference_memory:
                prompt = MEMORY_BLOCK.format(memory=self.preference_memory) + prompt
            # The live detector treats transport errors as progress. In evaluation
            # fail the point instead of silently awarding a correct negative.
            _, verdict = request_object(
                trigger["id"],
                "support judge",
                prompt,
                partial(
                    segment_processor._observe,
                    image_paths=[],
                    system_prompt=detector._judge_prompt
                    + "\nFor this replay, should_intervene means the user would value "
                    "an offer, including help that can wait. Apply learned user preferences "
                    "when available and consider evidence of completion. Add an urgency field "
                    'to the JSON: "now" when waiting would reduce the benefit, '
                    '"can_wait" for deferrable help, or null for silence.',
                    model=self.model,
                ),
            )
            if type(verdict.get("should_intervene")) is not bool:
                raise ValueError(
                    "Coco judge omitted its boolean should_intervene verdict"
                )
            suggestions = []
            if verdict["should_intervene"]:
                urgency = verdict.get("urgency")
                if urgency not in ("now", "can_wait"):
                    raise ValueError(
                        "Coco judge must predict now or can_wait for an offer"
                    )
                # Use the production suggestion prompt, generator and parser with
                # live memory/screen tools disabled for an isolated recorded subject.
                tutor = TutorAgent(
                    self.tutor_model,
                    instant.INSTANT_SYSTEM_PROMPT,
                    enable_memory_tool=False,
                    enable_screen_tool=False,
                )
                prompt = instant._build_user_prompt(
                    self.context,
                    task,
                    [],
                    memory=self.preference_memory,
                    has_screenshots=bool(images),
                )
                title = request_suggestion_title(
                    trigger["id"],
                    prompt,
                    partial(
                        tutor.tutor_with_metrics,
                        image_paths=images,
                        operation="instant_suggestion",
                    ),
                )
                self.offers[trigger["id"]] = title
                suggestions.append({"tasks": [title], "urgency": urgency})
        return {
            "type": "prediction",
            "trigger_id": trigger["id"],
            "workflow": workflow,
            "support": suggestions,
        }

    def answer(self, question):
        prompt = json.dumps(
            {"replayed_activity": self.context, **question["payload"]},
            ensure_ascii=False,
        )
        _, fields = request_object(
            question["id"],
            "recall",
            prompt,
            partial(
                prompt_to_text_with_metrics,
                self.model,
                "Answer from the replay only. Return a JSON object keyed by "
                "the requested fields. Use null for unknown values.",
            ),
        )
        return {
            "type": "answer",
            "trigger_id": question["id"],
            "fields": fields,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    if args.env_file:
        if not args.env_file.is_file():
            parser.error(f"No env file at {args.env_file}")
        load_dotenv(args.env_file)
    os.environ.setdefault("COCO_LITELLM_RATE_LIMIT_RETRIES", "5")
    agent = CocoBaseline()
    completed = 0
    day = None
    started = monotonic()
    for line in sys.stdin:
        event = json.loads(line)
        with redirect_stdout(sys.stderr):
            if event["type"] == "start":
                print("Coco replay started", file=sys.stderr, flush=True)
                reply = {"type": "ready", "in_reply_to": event["id"]}
            elif event["kind"] == "activity":
                if event["day"] != day:
                    day = event["day"]
                    print(f"Processing {event['id']}", file=sys.stderr, flush=True)
                window_started = monotonic()
                reply = agent.predict(event)
            elif event["kind"] == "preference_feedback":
                agent.learn_preferences(event)
                continue
            elif event["kind"] == "question":
                print(f"Answering {event['id']}", file=sys.stderr, flush=True)
                reply = agent.answer(event)
            else:
                raise ValueError(f"Unsupported event: {event.get('kind')}")
        print(json.dumps(reply), flush=True)
        if reply["type"] == "prediction":
            completed += 1
            now = monotonic()
            print(
                f"Window {completed} complete | {event['id']} | "
                f"{now - window_started:.1f}s this window | {(now - started) / 60:.1f} min elapsed",
                file=sys.stderr,
                flush=True,
            )
        elif reply["type"] == "answer":
            print(
                f"Answered {event['id']} after {completed} windows",
                file=sys.stderr,
                flush=True,
            )


if __name__ == "__main__":
    main()
