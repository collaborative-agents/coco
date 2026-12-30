# Teamily follow-up experiment

This is an exploratory policy developed after reviewing the test annotations and previous errors. The second half is a development benchmark for this policy. Evaluate on fresh episodes before drawing conclusions about transfer.

Use the environment and private run directory from [README.md](README.md). Run from `eval/usersense` and supply `NV_INFERENCE_API_KEY` or add `--env-file`. The endpoint receives private data. Use a fresh output directory for a new run.

```bash
export PYTHONPATH="$PWD/src"
umask 077
python experiments/teamily/followup_run.py "$run/config.json" "$run/followup" --workers 6
```

All three specialist agents use the same SQLite-freehand adapter. Each half starts with fresh memory. The runner executes the two halves independently, verifies the ledgers and saves the source hashes, chronological split and results. No task IDs, opportunity timestamps, private rubrics or judge verdicts are supplied to the agent. The hand-written routing conditions and task instructions reflect the observed errors and domains.

- QA C checks blocked testing, deployment drift, unconfirmed migrations and routing changes.
- Ops B checks access requests, loss estimates, release escalations and vendor ownership.
- QA D checks recurring incidents, security ownership, monitoring, cost accounting and outstanding decisions.
- Shared rules connect payment alerts, recurring customer problems, top-up authority and consumption forecasts to the relevant roles.

The agent groups human messages by channel and selects one objective. It looks up up to 18 previous records per topic and up to 48 recent messages from the relevant channel in the last 20 windows. Related records can include automated results and earlier messages in other channels. If no new rule applies, earlier specialist rules can supply the objective. Luna chooses whether to offer a task and drafts the text. Only public observations and previous offers are used for that decision.

The `signal` and `proposal` tables live in each trial's `agent/observations.sqlite`. The five-day duplicate filter suppresses the same new rule in the same channel after an offer. It can suppress an unrelated issue of the same kind. A single objective can also miss concurrent needs. Earlier specialist rules rely on Luna's check against previous offers.
