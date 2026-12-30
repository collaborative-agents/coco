# Teamily policy transfer

Run from `eval/usersense` with the UserSense environment activated and `NV_INFERENCE_API_KEY` exported. Alternatively pass `--env-file` to the two inference commands. Keep the output directory private. It contains chats, labels and model replies. The configured inference endpoint receives these inputs.

```bash
export PYTHONPATH="$PWD/src"
umask 077
mkdir -p ../../logs/usersense
run=$(mktemp -d ../../logs/usersense/teamily-transfer-XXXXXXXX)
cat > "$run/config.json" <<'JSON'
{
  "data": "/data/shaoyj/teamily/always_on_samples_20261218/episodes",
  "cutoff_ns": 573000000000000,
  "model": "openai/openai/gpt-6-luna",
  "judge": {
    "model": "openai/openai/gpt-6-sol",
    "endpoint": "https://inference-api.nvidia.com/v1"
  }
}
JSON
python experiments/teamily/optimize.py "$run/config.json" "$run/learned" --workers 5 --rounds 2
python experiments/teamily/controls.py "$run" --workers 5
python experiments/teamily/report.py "$run"
```

For an additional fixed control, append `--fixed /path/to/agent.py` to the controls command. Supply a self-contained frozen SQLite-freehand adapter with its dependencies beside it. To use a historical baseline pass `--baseline /path/to/original.py`. Both must accept `--freehand-total-queries`. Keep these files and their dependencies unchanged when resuming. Run the same commands to resume with the same configuration. A trial takes the first complete replay from up to three attempts. Model calls are stochastic. Regrading in report.py is offline and checks saved judge decisions, without resampling them.

## Protocol

- Use one timestamp for every participant. This cutoff falls after 93 of Engineer E's 187 windows. Every split starts with the initial team snapshot and empty agent memory. Reject a cutoff inside a window, across a card's anchors, or with overlapping event or shared opportunity IDs between train and test.
- On each prefix, Luna proposes one rule per annotated opportunity using the first anchor and grading criteria. Each rule contains an actor filter, groups of literal alternatives and an instruction. A match requires every group in one current channel. The model sees matching instructions, the current window, up to 60 recent messages from 12 preceding windows and previous offers. It can query SQLite or stay silent. Silence is automatic outside the gate.
- Replay each candidate against the training prefix. The next round receives which goals earned credit, trigger counts and examples of penalized offers on matching windows. Multiple rules can fire, so this feedback is approximate. Select by total training reward, then fewer offers, then earlier round. No gradient updates or generated executable code are involved.
- Freeze and hash all winners before any learned test replay. Personal uses the target's rules. Others concatenates all peer winners, excluding the target's training run. Pooled uses the target's winner followed by the peer winners. These are unions of rules, without further joint fitting. The same agent runs all three variants.
- Read `summary.md` and `summary.json` for individual and aggregate results. The transfer subtotal excludes Engineer E by default. Set `--exclude` to another episode directory name for a different subtotal. Trigger counts measure the gate. An anchor hit alone does not ensure a useful offer or credit.

The original five personas share events. Leaving one persona out still exposes peer perspectives on the same training conversations. Test rewards are correlated, and prior development used Engineer E. Use a new team or a later untouched period for an independent estimate.
