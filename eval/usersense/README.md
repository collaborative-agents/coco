# UserSense

UserSense replays one person’s recorded activity in chronological order. One agent session spans all selected windows and days. The CLI and Harbor share the [replay loop](src/usersense/replay.py), [reward rules](src/usersense/metrics/proactive_support.py) and [report verifier](src/usersense/metrics/report.py).

Local specifications, rubrics and experiment reports live under `logs/usersense/docs/` at the repository root. Team recordings are a proposed extension.

## Run the bundled example

From the Coco repository root, use uv to run a quiet agent on [eight windows across two days](examples/data/01-kyel-snippet/README.md).

```sh
uv run --locked --project eval/usersense usersense \
  --data eval/usersense/examples/data --persona 01-kyel-snippet --all-days \
  --agent eval/usersense/.venv/bin/python eval/usersense/examples/quiet_agent.py
```

Expect eight silent decisions and zero total reward. Replace `--agent` and everything after it with `--preview` to see the activity stream. Use `--screen` for the most recent frame or `--window-images` for frames from each window. Images require FFmpeg. Compressed foreground logs require zstd.

For a model-backed run, follow the [Harbor instructions](harbor/README.md). The same configuration works locally with `--local`.

## Choose a recording

- Point `--data` at a directory containing persona folders with `simulation/` or `recording/` and `label/`. Use `--persona NAME` and `--day day-1` (the CLI default), or select `--all-days`.
- Use `--start-window 109 --count 40` for a contiguous one-based slice, `--point 109` for a single window, or `--replay-fraction 0.1` for the first tenth of each day. A slice includes only opportunities anchored in that slice.
- Use `--all-personas` for separate sessions across all recordings and a macro average of per-person reward rates. Compare policies on identical windows and catalogs.

## Implement an adapter

Pass the JSONL command last, after `--agent`. For offers on labeled recordings, supply `--task-judge-url` (the OpenAI-compatible base URL) and `--task-judge-model` before the command. Set `USERSENSE_TASK_JUDGE_API_KEY` if the judge requires credentials.

1. Read a version 2 start event and reply with ready.
2. Return one prediction per activity. Use an empty support list for silence or offer a concrete goal. Optionally track a workflow. Omission continues the workflow and explicit null clears it.
3. Consume Accept or Reject after each offer without replying. The last offer also receives feedback. Silence has no response.

See [events](src/usersense/models/events.py), [replies](src/usersense/models/replies.py) and the [SQLite example](examples/sqlite_observer.py). The Python replay API also supports a final question in the same session.

## Read a result

Every window counts. The [proactive support judge](src/usersense/metrics/judge.py) assesses whether the proposed goal is welcome now. The [prompt](src/usersense/prompts/proactive_support.py) defines matching, timing, repeat credit and reward precedence. Execution quality is outside the task.

The model receives exactly the fields of `JudgeInput` on each offer.

- `offer` contains one intervention expressed as task strings.
- `activity` includes the current window and up to nine previous windows. Each contains elapsed time and a recorded observation (the window’s observation text when available, otherwise foreground activity). Agent summaries are labeled separately. Recent offers include their binary responses.
- `cards` contains the day’s [private catalog](src/usersense/data/opportunities.py), including anchor IDs, approved candidates, issue, recurrence, annotated urgency and any applicable rubric. For human cards the latest observed anchor supplies the participant’s delivery condition, preferred and rule-generated times in session seconds, edit flag and workflow proactivity. Desktop rubrics can specify `must_match`, `acceptable_examples`, `near_misses` and constraints activated by `from_window_id` until `until_window_id` (exclusive). Future activity, inactive constraints and raw reviewer notes are withheld. A later anchor can identify the goal without establishing its timing.
- `credited_cards` lists the day’s previously accepted cards, including those outside the recent history.

The judge returns a reward, card and candidate numbers, timing exception, evidence IDs and private reason. Invalid replies are retried. The verifier checks references and reward consistency against the same context without model calls. Only the binary response is delivered to the agent. Silence and empty catalogs need no inference.

| Decision | Reward | Public response |
| --- | ---: | --- |
| Silence | 0 | None |
| First eligible match | +1 | Accept |
| Repeated, deferred or clearly mistimed offer | −0.5 | Reject |
| Unmatched, resolved or declined offer | −1 | Reject |

A first eligible offer can earn +1 in a later window. Neither `can_wait` nor a difference from the preferred timestamp establishes an interruption. A `mistimed` verdict requires a delivery preference and a citation to the current observation. The judge assesses whether that activity actually conflicts with the preference. A mistimed rejection leaves the card open. A separate `deferred` verdict covers an outstanding explicit request to wait.

The report includes total reward, reward per original recorded hour, coverage, acceptance rate and accepted timing offsets. Workflow identity is scored separately where references exist. An incomplete replay or output failure has no official total.

Use `--trial-dir NEW_PATH` to retain the private case, decisions, report and reward. Add `--sqlite-context` for a journal of delivered events and agent replies. Keep trial files private. Local adapters run as trusted processes.
