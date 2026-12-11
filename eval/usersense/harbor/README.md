# UserSense as a Harbor task

One trial evaluates one agent on one persona’s ordered activity. The task owns the clock, evidence, training cutoff and scoring. Supply a candidate when launching the trial. The exported directory contains everything needed to replay and grade that recording, including private references. Give sandboxed candidates access through the replay service and keep the export on the evaluator’s host.

## Configure a run

Copy [example.toml](example.toml) into `eval/usersense/harbor/local/` and edit it there. The example uses the bundled Kyel recording, the SQLite router, and Qwen. With uv, Docker Compose, and ffmpeg available, run from the repository root:

```sh
./eval/usersense/harbor/run.py eval/usersense/harbor/local/my-run.toml
```

Set `data`, `persona`, and `day` to select a recording. Use `start_window` (one-based), `train_windows`, and `test_windows` for a contiguous excerpt, or use `train_percent` for a full day. For mounted recordings with compressed foreground timelines, install zstd. Set `agent` to `"sqlite"` or `"coco"`. Under `[inference]`, configure the model, endpoint, and the name of the environment variable holding the API key. The launcher reads the key from your shell or the repository’s `.env`.

Set `window_images = true` to include foreground activity and up to three chronological JPEGs per window. The exporter selects the first eligible frame and up to two frames following the largest visual changes that reach the RGB MSE threshold of 8,000. Windows without eligible frames carry foreground activity alone.

The launcher prints its directory under `logs/usersense/`. The task export is in `task/`, and Harbor writes its trial reports under `jobs/`.

## Replay protocol

| Exchange | Behavior |
| --- | --- |
| `GET http://replay:8000/events` | Read the current batch. Repeated reads return the same events. |
| `POST http://replay:8000/reply` | Submit `ready` for the initial `start`, then one `prediction` per activity. A valid reply commits the decision and returns the next batch. An invalid reply leaves the cursor in place. |
| `preference_feedback` | Consume the past labels before processing the next activity in the batch. Feedback requires no reply. |
| `done: true` | Consume any final feedback and exit. |

The candidate container includes the importable Python message models and a small HTTP client. The sidecar holds the ordered evidence and journals predictions. A separate verifier reads that journal and the hidden references. It reports support offer F1, any-candidate task match using normalized text, and urgency accuracy. Workflow is graded on every day with reference data, including training windows. A persona-wide score requires reviewed cross-day IDs. Undefined metrics appear as `null` in the report and are omitted from Harbor’s numeric rewards. An incomplete transcript earns `completed: 0`. This task currently exports foreground activity and grades workflow and proactive support. [Candidate instructions](template/instruction.md) · [Harbor sidecar artifacts](https://docs.harborframework.com/jobs/artifact-collection) · [Separate verifiers](https://docs.harborframework.com/tasks/separate-verifier)

## SQLite router

Set `agent = "sqlite"` in the run TOML. For each activity window, the router takes optional SQL actions up to the configured budget, then submits **one final action**. Each trial starts with fresh memory. [Router implementation](../examples/sqlite_observer.py)

### Observation space

| Prompt field | What the router receives |
| --- | --- |
| `current.event` | Trigger ID, day, window timing, foreground app, window ID, title, and foreground changes. |
| `current.frames` | Frame metadata and ordinal for each current screenshot. With `window_images = true`, the prompt includes 0–3 JPEGs in chronological order. |
| `recent_windows` | Up to 8 previously accepted windows, newest first. Each includes its trigger ID, activity summary, and prediction. |
| `memory` | Up to 16 active entries. Each has a key, value, and the trigger ID of its latest accepted edit. |
| `released_feedback_for_app` | Up to 8 released label examples associated with the current app. Held-out references stay with the verifier. |
| `sqlite_schema` | Table definitions for `replay` (delivered events, frames, released labels, accepted predictions) and `main` (observations and memory edits). |
| `queries` | After a query, its SQL and result: column names, rows, and a truncation flag, or an error. A JPEG result cell gives the zero-based index of its image attachment. |

### Action space

The model returns one JSON object per step. The `action` field selects its schema.

| Action | Required fields besides `action` | Effect |
| --- | --- | --- |
| `query` | `sql`: one read-only SQLite statement | Returns evidence to the router and keeps the current window open. |
| `silent` | `summary`, `workflow` | Ends the window with an empty support list. |
| `offer` | `summary`, `workflow`, `tasks` (1–3 task titles), `urgency` (`now` or `can_wait`) | Ends the window with one support offer. |

**Final action fields**

- `summary` is a nonempty description of the observed activity.
- `workflow` is an object with a stable `id` and a `goal`, or `null` if the evidence is insufficient.
- Both final actions accept one optional `memory_edit`. Supply `{"key":"…","value":"…"}` to add or revise an entry, or set `value` to `null` to retire it. Later windows see the edit once Harbor accepts the prediction.

**SQL limits**

- Set `max_queries_per_window` in the run TOML (default `2`; use `0` for direct decisions only). After the last allowed query, the router must choose `silent` or `offer`.
- Each query returns up to 50 rows, 16,000 serialized row characters, and 3 JPEGs, with a two-second SQLite progress deadline.
- For a historical screenshot, select `jpeg` from `replay.frame`. Current screenshots are already attached.

### Inspect a SQLite router decision

Each trial writes three databases under its `agent/` directory:

| File | Contents |
| --- | --- |
| `replay.sqlite` | Host journal of delivered evidence and accepted predictions. Join by trigger ID to verify acceptance. |
| `memory.sqlite` | Candidate observations and versioned memory edits. |
| `trace.sqlite` | Diagnostic events and deduplicated JPEGs. Only `main` and `replay` are exposed to the router’s SQL action. |

To inspect a window, run this in the trial’s `agent/` directory:

```sh
sqlite3 -readonly trace.sqlite "SELECT seq, kind, data FROM event WHERE trigger_id='01-kyel/day-1/w_0135' ORDER BY seq"
```

- **Model calls:** system prompt, user text, ordered image digests, model settings, returned text, usage, latency, and errors.
- **Decision steps:** validation retries, SQL and returned results, emitted prediction, and proposed memory edit.
- **Ordering:** `seq` gives event order; `at_ns` is Unix time in nanoseconds. Responses and errors reference their request sequence. An interrupted window can end at a request.
- **Scope:** the trace records the router/client boundary and contains original screenshots and prompts. The host-process adapter assumes trusted candidate code.

### OpenJEV router

Copy the example TOML into `harbor/local/`, keep the dataset and split settings, and set these values:

```toml
agent = "openjev"
window_images = true

[inference]
model = "openjev-4b"
endpoint = "https://inference-api.nvidia.com/openjev/v1/systemone"
api_key_env = "NV_INFERENCE_API_KEY"
```

- **Observation** — Current window's foreground activity and up to eight previously released training examples for the same app.
- **Screenshots** — With `window_images = true`, the router stacks the selected frames chronologically into one JPEG with session timestamps and sends it in `state.image`. NVIDIA’s hosted endpoint rejected a full-size inline sheet with a context-limit error and rejects top-level `assets`. Hosted image support is unverified. Windows with no eligible frame use text only.
- **Preferences** — Training labels enter the request only after release. Both positive and negative examples inform routing. Only positive examples supply candidate tasks. Test labels remain with the verifier.
- **Decision** — One System One request per window selects `silent`, `now`, or `can_wait`. If multiple tasks are available, a second choice in the same request selects one.
- **Task candidates** — Up to eight distinct tasks from positive released examples, plus a foreground-app summary option. Workflow identity is grouped by app.
- **Diagnostics** — The trial's `agent/trace.sqlite` stores requests, provider responses, failed attempts, and predictions. The router reads released feedback from `replay.sqlite`; its actions are fixed choices.

Launch from the repository root with `./eval/usersense/harbor/run.py eval/usersense/harbor/local/openjev-kyel-day-1-short.toml` after saving the TOML there.
