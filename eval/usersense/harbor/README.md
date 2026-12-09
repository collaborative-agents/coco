# UserSense as a Harbor task

One trial evaluates one agent on one persona’s ordered activity. The task owns the clock, evidence, training cutoff and scoring. Supply a candidate when launching the trial. The exported directory contains everything needed to replay and grade that recording, including private references. Give sandboxed candidates access through the replay service and keep the export on the evaluator’s host.

## Run the bundled Kyel excerpts

From the Coco repository root, use Docker with Compose, uv and Harbor 0.28.0. The bundled excerpts and quiet baseline run without model credentials. Choose an unused output directory for each export.

```sh
uv tool install 'harbor==0.28.0'
T="$(mktemp -d)"
uv run --locked --project eval/usersense python eval/usersense/harbor/build_task.py \
  --data eval/usersense/examples/data --persona 01-kyel-snippet --out "$T/demo"
export PYTHONPATH="$PWD/eval/usersense/harbor${PYTHONPATH:+:$PYTHONPATH}"
harbor run -p "$T/demo" -a jsonl_agent:JsonlAgent \
  --ak "command=python3 '$PWD/eval/usersense/examples/quiet_agent.py'"
```

The agent receives five labeled preference examples at the end of Day 1. The quiet baseline earns support F1 **0.0** because it misses the one positive Day 2 window. Workflow scores use each day’s published IDs. In the Harbor trial directory, open `verifier/reward.json` for the numeric scores and `verifier/report.json` for the denominators, per-window decisions and workflow mappings. The committed transcript is under `artifacts/trial/predictions.jsonl`.

## Run Kyel with Coco and Qwen

For NVIDIA inference, configure Coco in the repository’s `.env`. Place the following settings below your existing `NV_INFERENCE_API_KEY` entry. The hosted Qwen route disables thinking by default. Use an empty `COCO_HOSTED_MODEL_ROUTES` for this run so Coco uses the specified endpoint.

```dotenv
OBSERVER_MODEL=hosted_vllm/nvidia/qwen/qwen3.6-35b-a3b
TUTOR_MODEL=hosted_vllm/nvidia/qwen/qwen3.6-35b-a3b
HOSTED_VLLM_API_BASE=https://inference-api.nvidia.com/v1
HOSTED_VLLM_API_KEY=${NV_INFERENCE_API_KEY}
COCO_HOSTED_MODEL_ROUTES=
```

With the trajectory mounted, run the following from the repo root. Coco tracks workflows throughout, learns from the first 12 windows, and judges support on the remaining 28.

```sh
uv sync --locked
T="$(mktemp -d)"
uv run --locked --project eval/usersense python eval/usersense/harbor/build_task.py \
  --data ../Collecting-long-computer-use-trajectory/data --persona 01-kyel \
  --day day-1 --start-window 109 --train-windows 12 --test-windows 28 \
  --out "$T/kyel-40"
export PYTHONPATH="$PWD/eval/usersense/harbor${PYTHONPATH:+:$PYTHONPATH}"
harbor run -p "$T/kyel-40" -a jsonl_agent:JsonlAgent \
  --ak "command='$PWD/.venv/bin/python' '$PWD/eval/usersense/examples/coco_baseline.py' --env-file '$PWD/.env' --quiet-training"
```

For a full persona, omit all four day/window options and export to a fresh directory. Every Day 1 window gets a workflow prediction. After its last window the service releases Day 1 preference labels, and only later days count toward support scores. For an agent that runs inside Harbor, use its own `-a` option and the HTTP protocol below. The Harbor JSONL bridge starts a trusted adapter on the host so Coco can use its existing environment and credentials.

## What an agent sees

| Exchange | Behavior |
| --- | --- |
| `GET http://replay:8000/events` | Read the current batch. Repeated reads return the same events. |
| `POST http://replay:8000/reply` | Submit `ready` for the initial `start`, then one `prediction` per activity. A valid reply commits the decision and returns the next batch. An invalid reply leaves the cursor in place. |
| `preference_feedback` | Consume the past labels before processing the next activity in the batch. Feedback requires no reply. |
| `done: true` | Consume any final feedback and exit. |

The candidate container includes the importable Python message models and a small HTTP client. The sidecar holds the ordered evidence and journals predictions. A separate verifier reads that journal and the hidden references. It reports support offer F1, any-candidate task match using normalized text, and urgency accuracy. Workflow is graded on every day with reference data, including training windows. A persona-wide score requires reviewed cross-day IDs. Undefined metrics appear as `null` in the report and are omitted from Harbor’s numeric rewards. An incomplete transcript earns `completed: 0`. This task currently exports foreground activity and grades workflow and proactive support. [Candidate instructions](template/instruction.md) · [Harbor sidecar artifacts](https://docs.harborframework.com/jobs/artifact-collection) · [Separate verifiers](https://docs.harborframework.com/tasks/separate-verifier)
