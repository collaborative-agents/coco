# UserSense as a Harbor task

One trial evaluates one agent on one persona’s ordered activity. The task owns the clock, evidence, training cutoff and scoring. Supply a candidate when launching the trial. The exported directory contains everything needed to replay and grade that recording, including private references. Give sandboxed candidates access through the replay service and keep the export on the evaluator’s host.

## Configure a run

Copy [example.toml](example.toml) into `eval/usersense/harbor/local/` and edit it there. The example uses the bundled Kyel recording, the SQLite agent, and Qwen. With uv, Docker Compose, and ffmpeg available, run from the repository root:

```sh
./eval/usersense/harbor/run.py eval/usersense/harbor/local/my-run.toml
```

Set `data`, `persona`, and `day` to select a recording. Use `start_window` (one-based), `train_windows`, and `test_windows` for a contiguous excerpt, or use `train_percent` for a full day. For mounted recordings with compressed foreground timelines, install zstd. Select `sqlite` (default) or `sqlite-freehand` for a continuous conversation with SQL access. Under `[inference]`, configure the model, endpoint, and the name of the environment variable holding the API key. The launcher reads the key from your shell or the repository’s `.env`.

Harbor runs include foreground activity and up to three chronological JPEGs per window by default. Set `window_images = false` for a text-only run. The exporter selects the first eligible frame and up to two frames following the largest visual changes that reach the RGB MSE threshold of 8,000. Windows without eligible frames carry foreground activity alone.

The launcher prints its directory under `logs/usersense/`. The task export is in `task/`, and Harbor writes its trial reports under `jobs/`.

To rerun a prepared recording, pass `--reuse-task <previous-run>/task` to the launcher. Use the same persona, split, data and screenshot setting. The exporter checks the case and recording digest, copies the saved events (including JPEGs), and packages the current replay service and verifier. This uses the original snapshot of foreground activity and screenshots. Omit the flag to regenerate observations from changed recordings. Each launch creates a fresh trial and agent memory.

### Optional semantic task judge

Add this optional section to the run TOML to compute an additional task-match metric in the separate verifier. Existing trials and configs without a judge use normalized exact matching.

```toml
[task_judge]
provider = "openjev"
model = "openjev-4b"
endpoint = "https://inference-api.nvidia.com/openjev/v1/systemone"
api_key_env = "NV_INFERENCE_API_KEY"
```

The OpenJEV task judge receives text only, even when `window_images = true`. For each suggested and reference task pair, it uses the titles and the current window’s foreground activity and timing to decide whether the suggestions offer the same concrete action for the same target. The screenshot setting controls the rollout agent’s observations.

For an OpenAI-compatible judge, use `provider = "openai"`, its model ID, and a base URL ending in `/v1`. The endpoint must be reachable from the verifier container. The launcher reads the optional credential from the host environment or repository `.env`.

`any_candidate_match_rate` remains normalized exact match. `semantic_candidate_match_rate` gives credit for an exact match or a judge-confirmed equivalent proactive suggestion. Both use the same eligible held-out windows. Silence and failed predictions receive zero credit. Training windows are excluded. After three unsuccessful attempts the report records a per-window error, leaves the aggregate semantic rate undefined, and retains the exact and other rollout scores. Partial transcripts are graded over their accepted prefix.

### Offer timing and false alarms

The verifier reads each support card’s `windows` list from `opportunities.jsonl`. One actual offer in any held-out positive member window covers that card. The window-weighted `offer_precision`, `offer_recall`, and `offer_f1` credit all its positive member windows. For equal weight per card, use `opportunity_precision`, `opportunity_recall`, and `opportunity_f1`. A positive window without a card is a singleton. Explicit output failures retain their window-level penalties.

`false_alarm_rate` is the fraction of actual held-out yes decisions on labeled windows that occurred on a negative window (`wrong_yes / all_yes`). It is undefined when the agent never offered. `strict_window_f1` retains the original per-window score. Per-window reports include the original `offer_outcome` and the credited `span_offer_outcome`. Task and urgency judgments still use the actual suggestions.

## Replay protocol

| Exchange | Behavior |
| --- | --- |
| `GET http://replay:8000/events` | Read the current batch. Repeated reads return the same events. |
| `POST http://replay:8000/reply` | Submit `ready` for the initial `start`, then one `prediction` per activity. A valid reply commits the decision and returns the next batch. An invalid reply leaves the cursor in place. |
| `preference_feedback` | Consume the past labels before processing the next activity in the batch. Feedback requires no reply. |
| `done: true` | Consume any final feedback and exit. |

The candidate container includes the importable Python message models and a small HTTP client. The sidecar holds the ordered evidence and journals predictions. A separate verifier reads that journal and the hidden references. It reports support offer F1, any-candidate task match using normalized text, and urgency accuracy. Workflow is graded on every day with reference data, including training windows. A persona-wide score requires reviewed cross-day IDs. Undefined metrics appear as `null` in the report and are omitted from Harbor’s numeric rewards. An incomplete transcript earns `completed: 0`. This task currently exports foreground activity and grades workflow and proactive support. [Candidate instructions](template/instruction.md) · [Harbor sidecar artifacts](https://docs.harborframework.com/jobs/artifact-collection) · [Separate verifiers](https://docs.harborframework.com/tasks/separate-verifier)

## Replay v2 for SQLite and SQLite Freehand

One conversation spans the rollout, including the training cutoff and day boundaries. Each labeled training window follows this sequence:

```text
activity → accepted prediction → feedback for that prediction → next activity
```

The model sees its earlier turns, current screenshots and its trial-local `memory.json`. Its final decision can include a `memory_edit` to set a JSON value by key (null deletes). It can set `compact_to` to its own summary to replace earlier turns while retaining the latest decision. If the provider rejects the context size, the adapter logs a recovery and retries with the current window and JSON memory. Earlier events remain queryable. Three unsuccessful attempts produce a scored output failure.

Unlabeled training windows and held-out windows release no preference feedback. Feedback identifies its source window even if the model compacted its history. In Harbor, inspect `agent/memory.json` and `agent/trace.sqlite`. Prepared v1 recordings can supply the original screenshots; the exporter regenerates feedback in prediction order.

## SQLite router

Set `agent = "sqlite"` in the run TOML. For each activity window, the router takes optional SQL actions up to the configured budget, then submits **one final action**. Each trial starts with fresh memory. [Router implementation](../examples/sqlite_observer.py)

### Observation space

| Prompt field | What the router receives |
| --- | --- |
| `current.event` | Trigger ID, day, window timing, foreground app, window ID, title, and foreground changes. |
| `current.frames` | Frame metadata and ordinal for each current screenshot. With `window_images = true`, the prompt includes 0–3 JPEGs in chronological order. |
| `recent_windows` | Up to 8 previously accepted windows, newest first. Each includes its trigger ID, activity summary, and prediction. |
| `memory` | The trial-local JSON object with all accepted note edits. |
| `released_feedback_for_app` | Up to 8 released label examples associated with the current app. Held-out references stay with the verifier. |
| `sqlite_schema` | Table definitions for `replay` (delivered events, frames, released labels, accepted predictions) and `main` (observation summaries and replies). |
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

The SQLite router allows three model-call attempts per decision step. If the last attempt fails, the replay commits an `output_failure` for that window and continues. The marker records the failure kind (`invalid_output` or `model_error`), attempt count, decision step, and final request sequence in `agent/trace.sqlite`. The same failure appears in the launcher log and the verifier report’s `output_failures` list. Individual attempts and raw responses are in the trace.

On a labeled test window, the verifier charges a failed output as a false negative when support was wanted and a false positive otherwise. The window receives no workflow assignment. Training windows retain their usual exclusion from support scoring.

### Inspect a SQLite router decision

Each trial writes these artifacts under its `agent/` directory:

| File | Contents |
| --- | --- |
| `replay.sqlite` | Host journal of delivered evidence and accepted predictions. Join by trigger ID to verify acceptance. |
| `observations.sqlite` | Candidate observations and cached replies. |
| `memory.json` | Agent-editable keyed notes. |
| `trace.sqlite` | Diagnostic events and deduplicated JPEGs. Only `main` and `replay` are exposed to the router’s SQL action. |

To inspect a window, run this in the trial’s `agent/` directory:

```sh
sqlite3 -readonly trace.sqlite "SELECT seq, kind, data FROM event WHERE trigger_id='01-kyel/day-1/w_0135' ORDER BY seq"
```

- **Model calls:** system prompt, user text, ordered image digests, model settings, returned text, usage, latency, and errors.
- **Decision steps:** validation retries, SQL and returned results, emitted prediction, and proposed memory edit.
- **Ordering:** `seq` gives event order; `at_ns` is Unix time in nanoseconds. Responses and errors reference their request sequence. An interrupted window can end at a request.
- **Scope:** the trace records the router/client boundary and contains original screenshots and prompts. The host-process adapter assumes trusted candidate code.

### SQLite Freehand

Choose `agent = "sqlite-freehand"` in the run TOML or pass `--agent sqlite-freehand` to the same launcher. Data, images, model configuration, `--reuse-task`, and verifier metrics work as for `sqlite`. This SQL-based variant supplies the current event, frames, schema, and the model’s JSON memory. The model also receives newly released feedback and retrieves older events through read-only SQL and decides which evidence to carry forward. Replay exposes labels only after release.

The trial-wide SQL budget equals `max_queries_per_window × number of selected windows`, including training. For example, a five-window replay configured with 2 has ten queries available from the start. All executed query attempts consume budget, including SQL errors. The request shows remaining calls, elapsed time, and token usage for the previous model response when available. A query can choose a deadline of up to 30 seconds and clear earlier query results and their JPEGs from the current context. The factual replay journal remains available for later retrieval.

As with `sqlite`, either final decision can edit a keyed note or compact the conversation. Past decisions remain available via SQL. This implements the Freehand idea within the UserSense replay protocol using SQLite as the execution interface.

### OpenJEV router (rollout agent)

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
