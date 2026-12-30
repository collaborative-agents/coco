# UserSense

One rollout replays a person's recorded activity in order. The agent keeps one session across the selected windows and days, choosing at each window whether to offer support.

## Run one rollout with Harbor

From the Coco repository root, install `uv` and start Docker with Compose v2. The example uses FFmpeg for screen frames. Compressed recordings also require `zstd`.

1. Copy the [example config](harbor/example.toml) to the ignored local directory.

   ```sh
   mkdir -p eval/usersense/harbor/local
   cp eval/usersense/harbor/example.toml eval/usersense/harbor/local/my-run.toml
   ```

2. Set `NV_INFERENCE_API_KEY` in your shell or the repository's `.env`. The example uses the SQLite agent with GPT-6 Luna under `[inference]` and GPT-6 Sol under `[task_judge]`. Both tables require an explicit model and endpoint for model-backed runs. Keep secrets out of TOML.

3. Launch the rollout. The unmodified config uses [five bundled Day 1 windows](examples/data/01-kyel-snippet/README.md).

   ```sh
   ./eval/usersense/harbor/run.py eval/usersense/harbor/local/my-run.toml
   ```

For a credential-free smoke test, append `--agent quiet`. Expect five silent decisions and zero reward.

## Select part of a recording

Edit the top-level fields **above** `[inference]` in your TOML. For example, to run windows 109 through 148 of Kyel Day 1 on a full dataset, replace the data selection with the following.

```toml
data = "/data/shaoyj/usersense-data"
persona = "01-kyel"
day = "day-1"
start_window = 109
count = 40
```

- `data` points to the parent of the persona directory. Use an absolute path or a path relative to the Coco root.
- `start_window` is a **one-based position within the day**, independent of the recorded window ID. Set `count = 1` for a single decision. The requested range must fit.
- For a whole day, omit `start_window` and `count`. For all days, omit `day` as well.
- A slice starts with fresh memory and credit. Only opportunities anchored in the slice are included.

## Check the result

The launcher prints a directory under `logs/usersense/harbor-*/`. Open `jobs/*/*/verifier/reward.json` inside that directory and check `completed` is `1` before using `reward`. The adjacent `report.json` contains per-window decisions and aggregate metrics. Keep recordings and reports private.

See [Harbor options](harbor/README.md) for local execution and task reuse, or [AGENT.md](AGENT.md) for the code map and experiment workflow.

## Replay Teamily

Desktop remains the default. The [Teamily example](harbor/teamily.toml) selects
one supported person and all recorded days. Run it locally without model calls
from the repository root.

```sh
./eval/usersense/harbor/run.py eval/usersense/harbor/teamily.toml --local --agent quiet
```

Set `dataset = "teamily"` and point `data` at the export's `episodes` directory.
Use the episode directory name as `persona`. The day number in `index.json`
maps to `day-1`, `day-2`, etc. To check every episode in the sample, run

```sh
uv run --locked --project eval/usersense usersense --dataset teamily \
  --data /data/shaoyj/teamily/always_on_samples_20261218/episodes \
  --all-personas --agent python3 eval/usersense/examples/quiet_agent.py
```

Each activity contains the supported person and the newly visible events in
the annotated window. The first selected activity also carries the snapshot.
The original session timestamps span days. The agent offers help privately to
the supported person. The loader rejects goals without an approved DM route.
Screenshots and desktop workflow references are unavailable.

Overlapping opportunities have separate credit. A `now` card requires an
annotated anchor whose window closes by its deadline. A `can wait` card stays
in scope across selected days. A recorded resolution takes effect at the
first decision containing that event. A fresh slice has no prior credit or
history. The December sample has overlapping timelines and unreviewed AI
labels. Use shared opportunity IDs when comparing people.

## Replay public benchmarks

Use a local checkout of each linked repository. The same dataset, data and
persona values work in Harbor TOML and on the CLI. For example, from the
Coco root, run a credential-free replay with the quiet agent.

```sh
uv run --locked --project eval/usersense usersense --dataset proactiveagent \
  --data /path/to/ProactiveAgent/dataset/test_data \
  --day day-1 --start-window 1 --count 5 \
  --agent python3 eval/usersense/examples/quiet_agent.py
```

| Dataset | Data directory within checkout | Day order |
|---|---|---|
| [proactiveagent](https://github.com/thunlp/ProactiveAgent) | `dataset/test_data` | 12 traces in filename order |
| [pitch](https://github.com/Social-Futures-Lab/pitch) | `data` | 35 conversations in order of first appearance in the JSON |
| [pare](https://github.com/deepakn97/pare) | `data/samples` | 50 samples in Parquet row order |
| [osworld-persona](https://huggingface.co/datasets/collaborative-agents/OSWorld-Persona) | Dataset root containing the four persona directories | 32 test sessions per persona in order of first appearance |
| [knowu](https://github.com/ZJU-REAL/KnowU-Bench) | `src/knowu_bench/user_logs` | One day per profile variant |

ProactiveAgent, PITCH and PARE each run as one persona automatically.
Omit persona options in the CLI and Harbor TOML. By default one agent
replays all days, retaining memory and feedback across recordings.
Opportunity credit resets each day. Use `--day day-2` to start a fresh
session on the second recording. Days reflect replay order and can involve
different people.

For KnowU, select a profile with `--persona developer` or run every profile
variant with `--all-personas`. Use `--preview` in place of the agent to inspect
public events. Each dataset supplies its own modality and activity source.
Desktop media and workflow references are unavailable.

### OSWorld-Persona

Select `automation_first`, `eager_handson`, `learning_oriented` or
`reserved_drafts` with `--persona`, or use `--all-personas` for four separate
sessions. A single persona defaults to all test days. For example, from the
Coco root with a local [dataset checkout](https://huggingface.co/datasets/collaborative-agents/OSWorld-Persona), run

```sh
uv run --locked --project eval/usersense usersense --dataset osworld-persona \
  --data /path/to/OSWorld-Persona --all-personas \
  --agent python3 eval/usersense/examples/quiet_agent.py
```

Each persona needs `train/annotations.json` and `test/annotations.json`.
The first selected activity includes the full training history of observations,
session IDs, timestamps and `want_support` labels. This can be hundreds of
examples. Training rows do not earn rewards. The adapter never reads the
oracle profile in `metadata.json`. Public event IDs omit the persona name.

Each test session becomes a day. Within a day, decisions follow the recorded
elapsed times. The agent sees the summarized observation, session ID and
timestamps. Add `--window-images` (Harbor `window_images = true`) for both
test screenshots or `--screen` on the CLI for just the latest. Image modes
require the corresponding `test/images/` files. Training history is text only.

The private `want_support` label determines whether a window has a card.
For positive windows, the adapter derives support candidates from user
intent and supplies the rationale and required context to the UserSense judge.
Completed reports also include `support_decisions`, which compares offer
presence directly against the binary labels, independently of task matching.

The adapter uses the [OSWorld-Persona dataset](https://huggingface.co/datasets/collaborative-agents/OSWorld-Persona)
by Shao et al., [Deep Personalization](https://arxiv.org/abs/2611.13457),
licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

### Scoring

These offline replays use UserSense support grading. They do not run the
upstream simulators or reproduce official benchmark scores.

- ProactiveAgent exposes each observation. Only positive task status with
  nonempty candidates creates a card. Four positive observations in the
  inspected release lack candidates and remain unscored as opportunities.
- PITCH replays each conversation once. Each surfaceable knowledge item
  has one private neutralized response and earns credit once across the
  union of its inclusive acceptable turn ranges.
- PARE replays the study sample's notifications and actions. Only proposals
  accepted by the simulated user create cards at the final context turn.
  Sample numbers hide scenario names and depend on file order.
- KnowU replays one independent phone scenario per Python routine in
  filename order. Keep `user_profile/` and `tasks/definitions/routine/`
  beside `user_logs/`. UserSense reads the routine classes and their habit
  keys without running the upstream code. It projects the initial device
  state into text and uses the routine's pre-consent decision. A matching
  habit creates a private card with the habit description and action. An
  absent habit leaves a silent window. The first selected window includes
  the persona's historical actions without signal or category annotations.
  Logs never determine the labels. The agent offers help through UserSense.
  Android execution and subsequent consent or rejection are outside this replay.

The [tested KnowU revision](https://github.com/ZJU-REAL/KnowU-Bench/tree/928ba4c2c8e3451e62f0eb88db61f04146a50714/src/knowu_bench/tasks/definitions/routine)
has 16 routines per persona. The four clean profiles yield 23 opportunities
across 64 decisions. The four `_noise_25pct` variants reuse those labels
with different histories. Running `--all-personas` includes both sets.

PITCH, PARE and KnowU use one synthetic second per decision. ProactiveAgent
uses recorded gaps with a one-second first window and a millisecond minimum.
Compare coverage and acceptance within a dataset. Reward per hour depends
on these timing conventions.
