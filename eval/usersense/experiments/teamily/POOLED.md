# Learning Teamily policies across personas

Use the environment and private run directory described in [README.md](README.md). Run these commands from `eval/usersense` after setting `NV_INFERENCE_API_KEY` or pass `--env-file` to each command. Each stage uses the same config, including the data path, model, judge and time boundary.

```bash
export PYTHONPATH="$PWD/src"
umask 077
out="$run/pooled"
python experiments/teamily/pooled_fit.py "$run/config.json" "$out"
python experiments/teamily/pooled_run.py "$run/config.json" "$out"
python experiments/teamily/pooled_refine.py "$run/config.json" "$out"
python experiments/teamily/pooled_compare.py "$run/config.json" "$out"
```

Run each stage once per directory. Resume an interrupted stage using the same command. Use a new directory for different code or data. Keep the directory private. It holds conversations, training examples, learned guidance, model responses and judge decisions.

## Learning and replay

1. **Shared detector.** Split every episode at the same instant. Reject overlapping events and opportunities. Combine first-half labels by shared opportunity ID and retain the set of beneficiaries. Use Luna to learn common signals and a short guide for each role. A proposal contains a concrete task, a confidence score and relevance scores by person.
2. **Thresholds.** Run a permissive policy for each target and record the actual first-half rewards. Search minimum confidence, personal relevance and combined score. Regrade the adjusted policy through a fresh replay because suppressing an offer changes which opportunities are still available. Retain the better training result.
3. **Personal review.** Distill the first-half mistakes and desired outcomes for each person. Look for specific unfinished work in the current conversation when the person is involved or has a relevant proposal. Compare allowing both strong and essential offers with allowing only essential ones.
4. **Hybrid.** Retain the previous specialist policy for specific patterns. For other tasks require evidence from the shared detector or the personal review. Provide the draft as a hypothesis for the specialist to check. Compare to the earlier candidates on the first half. Rank by reward, then acceptances, then fewer offers. Exact ties keep the first candidate.

Each independent detector call uses the current public window and up to 42 earlier messages from its channels. The batch jobs populate a cache keyed by model, prompt, learned guidance and public context. Each SQLite agent reconstructs its input from delivered events only. Identical inputs reuse a proposal. A missing entry can be generated online. The cache does not store judgments. Model calls made during batch processing are outside the SQLite trace, so its request count is not an inference cost estimate.

## Reading the outputs

Each stage freezes its choice before scoring the second half. The final choices are in `hybrid/frozen.json` and verified scores are in `hybrid/results.json`. Follow each winner to its policy file and use the matching agent with the usual SQLite-freehand flags. For the hybrid agent pass the persona suffix (`qa_c`, `ops_b` or `qa_d`) first. All agents then take the policy path and the cache directory as positional arguments.

| Winner | Agent |
| --- | --- |
| broad or adjusted | pooled_agent.py |
| essential or inclusive | pooled_review.py |
| hybrid | pooled_hybrid.py |

The guidance uses all first-half labels, including the three targets. This measures personalization with shared training data. It does not estimate performance on a new persona without examples. Repeated evaluations on these periods are exploratory. The supplied Teamily labels are AI-generated with hindsight and have no human review.

## Separate timing experiment

After the review stage, run the following to fit a shared logistic classifier for windows containing an opportunity anchor.

```bash
python experiments/teamily/pooled_validate.py "$run/config.json" "$out"
```

The classifier uses message counts, participation, mentions and bilingual topic indicators, with shared weights and smaller role-specific interactions. Each first-half date is scored with that date excluded for all five people. Each target chooses a threshold maximizing F0.5 on these predictions, prioritizing precision. Only the timing model uses these folds. The downstream review policy was learned on the whole first half. The classifier is then refit on all first-half windows with human messages. The resulting policy uses `pooled_gate.py` with the policy file under `validation/<person>/` and the same cache. Results are stored in `validation/results.json`. This is a separate comparison and does not change the hybrid choice.
