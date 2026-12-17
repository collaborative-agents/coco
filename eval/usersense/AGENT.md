# Working on UserSense

Run commands from the Coco repository root. Paths in the code map are relative to `eval/usersense/`. Start with the [single-rollout instructions](README.md).

## Follow a decision through the code

| Component | Files | Responsibility |
| --- | --- | --- |
| Launcher | [harbor/run.py](harbor/run.py), [harbor/example.toml](harbor/example.toml) | Read TOML, configure agent and judge separately, build the task and launch Harbor or a local trial. |
| Data | [trajectory.py](src/usersense/data/trajectory.py), [opportunities.py](src/usersense/data/opportunities.py) | Select windows, prepare public activities and optional frames, and construct the private opportunity catalog from simulated or human annotations. |
| Packaging | [harbor/build_task.py](harbor/build_task.py), [harbor/template/](harbor/template/) | Bundle the replay stream, private case, environment service and verifier. Edit the source or template. Generated tasks are snapshots. |
| Agent | [harbor/jsonl_agent.py](harbor/jsonl_agent.py), [examples/](examples/), [replay_store.py](src/usersense/data/replay_store.py) | Run one JSONL adapter process per rollout. The SQLite adapter uses a store of delivered events and replies. |
| Environment | [env.py](src/usersense/env.py), [protocol.py](src/usersense/protocol.py), [models/](src/usersense/models/) | Reset and step the episode, validate actions and expose observations and binary feedback. |
| Drivers | [Harbor replay service](harbor/template/environment/replay/service.py), [local driver](src/usersense/cli/persona.py) | Drive the shared environment and record private decisions. |
| Grading | [SupportEvaluator](src/usersense/metrics/proactive_support.py), [judge](src/usersense/metrics/judge.py), [prompt](src/usersense/prompts/proactive_support.py), [inference](src/usersense/inference.py) | Select eligible cards, grade offers, validate verdicts and maintain credit. |
| Verification | [verify.py](harbor/template/tests/verify.py), [report.py](src/usersense/metrics/report.py), [workflow.py](src/usersense/metrics/workflow.py) | Verify the saved ledger offline, compute support metrics and report workflow tracking separately. |

## Run an experiment

1. Copy `harbor/example.toml` into `harbor/local/` as described in the README. Choose the persona, day, window range and image setting. Start with a short slice. The bundled Day 1 has only five windows.
2. Check the transport with the quiet agent. The first command runs locally. The second exercises Docker and Harbor. Neither calls a model.

   ```sh
   ./eval/usersense/harbor/run.py --local --agent quiet
   ./eval/usersense/harbor/run.py --agent quiet
   ```

3. Configure the models and run a baseline. The agent endpoint receives observations and the judge endpoint receives private annotations. Use providers approved for the recording. The replay container must be able to reach the judge endpoint.

   ```sh
   config=eval/usersense/harbor/local/my-run.toml
   ./eval/usersense/harbor/run.py "$config" --agent sqlite --policy baseline
   ```

4. For a policy comparison, substitute the printed baseline directory below. Use the same TOML and change only the policy. SQLite supports `baseline`, `selective` and `evidence`. The other adapters are `quiet`, `sqlite-freehand` and `coco`.

   ```sh
   baseline_dir=logs/usersense/harbor-REPLACE_WITH_RUN_ID
   ./eval/usersense/harbor/run.py "$config" --agent sqlite --policy evidence \
     --reuse-task "$baseline_dir/task"
   ```

   Reuse checks the private case and recording digest and replays the prepared events with fresh agent memory. Rebuild from source when changing the recording, selection, media, labels or judge config.

5. Record the revision, config, overrides, prompt version and run directory. Keep secrets out of saved configs. Store reports and experiment scripts under `logs/usersense/`. Preserve earlier results when rerunning.

## Interpret and reproduce results

- Harbor writes `reward.json` and `report.json` under `jobs/*/*/verifier/` in the printed run directory. With `--local`, look under `trial/` alongside `decisions.jsonl`. Verify completion and the expected window count. Investigate missing decisions or adapter failures before comparing scores.
- Compare cumulative reward, offer count, acceptance rate and coverage on identical selections. Check `report.json` under `proactive_support` for counts and `windows` for individual decisions. Different slices can have different opportunity budgets.
- For a judge-only experiment, replay saved predictions in order through a fresh `SupportEvaluator` for each rollout. Call `evaluate(prediction)` without `recorded`. Rebuild interaction history and credit from the new judgments. Verify the resulting rows with `grade(case, rows)`. Passing old judgments via `recorded` verifies them without inference. Fixed predictions reflect the original feedback, so rerun the agent to measure adaptation.

## Preserve these boundaries

- Deliver one activity at a time. The agent sees public observations and Accept or Reject after an offer. Keep numeric rewards, private decisions, labels, judge reasons and future activity out of agent input.
- At each decision, include current anchors and earlier same-day `can_wait` cards. Keep stable IDs even when the list has gaps. Only +1 consumes credit. An expired credit can still identify a repeat. Keep the online grader and offline verifier consistent.
- Silence earns 0. The judge evaluates the proposed goal and timing. Execution quality is outside the task. A failed adapter output has no reward and invalidates the official total.

## Test changes

Run the suite from the repository root. The integration tests use local HTTP servers and subprocesses.

```sh
uv run --locked --project eval/usersense python -m unittest discover -s eval/usersense/tests -p 'check_*.py'
```

For grading changes, start with `tests/check_judge.py` and `tests/check_support.py`. For protocol or transport changes, check `tests/check_env.py`, `tests/check_online.py` and `tests/check_harbor.py`.
