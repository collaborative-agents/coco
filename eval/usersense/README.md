# UserSense

UserSense replays one person’s recorded computer activity across hours or days. Every agent sees the same events in chronological order and can build its own memory as it goes. Researchers can use one recording to study different questions about what an agent learns and when it should act.

## What can you study?

| Use case | How it uses the replay |
| --- | --- |
| Proactive support | At each activity window, the agent can suggest a task or stay quiet. In a full replay, each labeled training prediction is followed by that window’s support feedback. Later labeled windows are scored for offer F1, candidate-task match and urgency accuracy. |
| User modeling | The agent can track which workflow the user is pursuing, including when they return to earlier work. The CLI and Harbor score workflow identity across all days with reference data. The Python replay API also accepts a final question, such as “Which draft did I return to, and what did I still need to add?”, and returns the agent’s answer from the same session. Question grading is outside the current CLI and Harbor reports. |
| Timed task execution **(WIP)** | The agent receives a task at a particular point in the recording. |

## Launch a Harbor run

Configure your Harbor run in TOML. Copy [harbor/example.toml](harbor/example.toml) to `eval/usersense/harbor/local/my-run.toml`. The example runs the SQLite agent in one continuous session on five bundled Kyel windows with screenshots. Edit the recording, split, agent, and model settings in your copy. Supply the credential named by `api_key_env` in your shell or the repository’s `.env`.

From the Coco repository root, with uv, ffmpeg, and Docker Compose available, launch your configuration:

```sh
./eval/usersense/harbor/run.py eval/usersense/harbor/local/my-run.toml
```

The launcher prints the run directory under `logs/usersense/`. Under `jobs/<job>/<trial>/`, check `verifier/reward.json` for `completed: 1`, `verifier/report.json` for scores, and `agent/` for the event journal (`replay.sqlite`), editable notes (`memory.json`), and decision log (`trace.sqlite`). [Harbor configuration guide](harbor/README.md)

## Run a replay

Run the commands below from the repository root with Python 3.12+ and uv.

### 1. Smoke-test the bundled recording

The quiet agent replays the eight windows in `examples/data/01-kyel-snippet` locally. This test needs no bucket mount or model credentials.

```sh
uv run --locked --project eval/usersense usersense \
  --data eval/usersense/examples/data --persona 01-kyel-snippet --all-days \
  --agent python3 eval/usersense/examples/quiet_agent.py > usersense-smoke.json
```

In `usersense-smoke.json`, expect eight entries in `windows` and a `proactive_support.feedback_examples` count of five for Day 1. The agent stays quiet on all three held-out Day 2 windows. It misses one positive and correctly stays quiet twice, so `proactive_support.offer_f1` is `0.0`. [Clips, accessibility data and timing](examples/data/01-kyel-snippet/README.md)

To try Coco on the same snippet, configure the models and provider credentials in the repository’s `.env`, then run the following commands.

```sh
uv sync --locked
uv run --locked --project eval/usersense usersense \
  --data eval/usersense/examples/data --persona 01-kyel-snippet --all-days --timeout 3600 \
  --agent .venv/bin/python eval/usersense/examples/coco_baseline.py \
  --env-file .env --adaptation day1 > coco-smoke.json
```

### 2. Mount the full recordings

If the bucket is already mounted, set `DATA` to the existing mount and go to step 3.

For a new mount, install the Hugging Face CLI, and run the following command.

```sh
brew install hf hf-mount zstd
hf auth login
DATA="$HOME/usersense-data"
mkdir -p "$DATA"
HF_TOKEN="$(hf auth token)" hf-mount start --read-only bucket \
  collaborative-agents/proactive-agent-data-engine-trajectories "$DATA"
ls "$DATA"
```

### 3. Launch each persona

With Coco configured as in step 1, define this function in the shell where you set `DATA`. It keeps one agent session across days. Progress goes to the terminal and the JSON report goes to stdout.

```sh
run_persona() {
  local persona="$1"
  shift
  uv run --locked --project eval/usersense usersense \
    --data "$DATA" --persona "$persona" --all-days --timeout 604800 "$@" \
    --agent .venv/bin/python eval/usersense/examples/coco_baseline.py \
    --env-file .env --adaptation day1
}
```

For a quick test, replay 1% of each day and aim for 25% positive support windows in the held-out excerpts.

```sh
run_persona 01-kyel --replay-fraction 0.01 --support-positive-fraction 0.25 > 01-kyel-quick.json
run_persona 02-qiao --replay-fraction 0.01 --support-positive-fraction 0.25 > 02-qiao-quick.json
```

`--replay-fraction` selects one contiguous excerpt per day, rounding the window count up. Day 1 uses its earliest windows for adaptation. Later days also start at the beginning unless you set `--support-positive-fraction`. That flag picks the earliest excerpt closest to the requested share of windows labeled as needing support. Test labels stay private. Check `sampling.by_day` in the report for the actual counts and trigger IDs. Selecting by label changes the support prevalence, so use those scores for smoke testing.

For the full recordings, omit both flags.

```sh
run_persona 01-kyel > 01-kyel-results.json
run_persona 02-qiao > 02-qiao-results.json
```

Each report contains per-window decisions and aggregate scores. Coco tracks workflow from Day 1. It predicts throughout training and learns from feedback before making scored support decisions on Days 2–5.

For a shorter Kyel run on the mount, replace `--all-days` with `--day day-1 --start-window 109 --train-windows 12 --test-windows 28` and choose a separate report filename. This learns from windows 109–120 and scores support on windows 121–148.

To evaluate another adapter, replace the command and arguments after `--agent`. Use `--preview` in place of `--agent …` to inspect the event stream.

Harbor runs can report semantic candidate-task match alongside normalized exact match. Configure the optional judge in the run TOML. [Harbor task judge settings](harbor/README.md#optional-semantic-task-judge)
