# UserSense in Harbor

Run commands from the Coco repository root. Install uv and FFmpeg. Docker Compose is required for Harbor, and zstd is needed for compressed recordings.

## Smoke test

Both commands use the five bundled Day 1 windows and require no model credentials.

```sh
./eval/usersense/harbor/run.py --local --agent quiet
./eval/usersense/harbor/run.py --agent quiet
```

## Run a policy

Copy [example.toml](example.toml) into `eval/usersense/harbor/local/my-run.toml`. Set the key named by `api_key_env` in the shell or repository `.env`. Keep credentials out of the TOML.

```sh
./eval/usersense/harbor/run.py eval/usersense/harbor/local/my-run.toml --policy evidence
./eval/usersense/harbor/run.py eval/usersense/harbor/local/my-run.toml --policy evidence --local
```

- Set `data` to the parent directory of `persona`. Omit `day` to include all days. For an excerpt use one-based `start_window` and `count`.
- SQLite runs one session with the `baseline`, `selective` or `evidence` policy. Other adapters include `quiet`, `sqlite-freehand` and `coco`. Coco uses the repository virtual environment.
- Every agent except `quiet` requires a separate `[task_judge]` table with `endpoint`, `model` and optionally `api_key_env`. The example selects GPT-6 Sol for grading and GPT-6 Luna for the agent. Use an OpenAI-compatible base URL ending in `/v1` for providers serving `/v1/chat/completions`. The replay container must be able to reach the judge. Model runs send observations to the agent provider and private rubric content to the judge provider. Use approved providers for the recording.
- To reuse prepared events across policies, pass `--reuse-task PATH_TO_PREVIOUS_TASK`. The builder checks the case and event digest. Each trial starts with fresh agent memory.

### Teamily engineering policies

For a Teamily configuration with inference and judge settings, use
`--agent sqlite-freehand --policy handoff`. The default policy is unchanged.

The handoff policy looks for the supported person replying after a human
question in the same channel within six hours and eight human turns. It
uses only delivered chat from SQLite. Other windows stay silent without a
model call. The model checks whether the exchange clarifies an untracked defect
with a concrete cause and fix. The intended offer is a draft issue for the
relevant teammate. This deliberately trades coverage for fewer interruptions.
Compare full rollouts with the same prepared task and fresh memory.

For broader engineering coordination, use
`--agent sqlite-freehand --policy coordination`. This experimental policy was
tuned on the Engineer E episode using its annotations and observed errors.
Treat that person's scores as in-sample. At runtime it uses public chat,
its own previous offers and released feedback. The agent never loads rubrics.
English and Chinese cues select possible tasks, such as following up on a
review or resolving unclear ownership. A window without a cue gets a silent
prediction. For other windows the model checks the proposed tasks against
the latest conversation, up to 90 human messages from the preceding 15
windows and its offer history. It may use the shared SQL budget for more
context. The cues can miss paraphrases and unrelated conversations can
trigger a check. Both policies leave desktop and default behavior unchanged.

## Review the implementation

1. [run.py](run.py) reads the configuration and [build_task.py](build_task.py) packages the activities and private case.
2. [jsonl_agent.py](jsonl_agent.py) runs the adapter. The [replay service](template/environment/replay/service.py) uses the [protocol adapter](../src/usersense/protocol.py) to reset [UserSenseEnv](../src/usersense/env.py) after the ready reply and step it once per prediction. It records the judgment before delivering binary feedback.
3. [verify.py](template/tests/verify.py) checks the recorded decisions with [grade](../src/usersense/metrics/report.py). Verification makes no model calls.

The launcher prints the run directory under `logs/usersense/`. Harbor puts `report.json` and `reward.json` under `jobs/*/*/verifier/`. Local mode runs a trusted adapter with the same prepared events and stores `case.json`, `decisions.jsonl`, `report.json` and `reward.json` under `trial/`. Keep both the task and results private.
