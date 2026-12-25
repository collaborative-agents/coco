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
