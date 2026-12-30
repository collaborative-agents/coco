# Learning a policy per person

Work in `eval/usersense` with the UserSense environment and `NV_INFERENCE_API_KEY` set. The [experiment setup](README.md) defines `$run/config.json` and `PYTHONPATH`. Use a separate private directory per experiment. The configured endpoint receives training examples and replay messages.

## Fit the learner and evaluate personal policies

```bash
python experiments/teamily/meta.py "$run/config.json" "$run/meta" \
    --people ep02_manager_a ep03_qa_c ep04_ops_b
```

Omit `--people` for all episodes. The runner uses the same global chronological cutoff and overlap checks as the original experiment. It writes the chosen learning parameters to `recipe.json` and an individual deployable JSON policy per episode. It hashes the policies in `frozen.json` before launching any test replays. See `results.json` for verified reward, offers, accepted offers and anchor coverage. The runner retries invalid trials up to three times and uses the first complete one.

## Adapt to one new history

```bash
python experiments/teamily/meta.py "$run/config.json" "$run/new-user.json" \
    --recipe "$run/meta/recipe.json" --train-case /path/to/training/case.json
```

Use a training-only UserSense Teamily case with a single supported person, ordered windows, observations and annotated opportunity cards. No test set, peer histories or peer policies are needed. The agent command is `python experiments/teamily/meta_agent.py "$run/new-user.json"` inside the SQLite-freehand harness. This policy is bound to the supported person's identity. To evaluate new episodes without refitting the learner, pass the frozen `--recipe` to the experiment command and use a new output directory.

## What is learned

1. The outer loop evaluates 15 combinations of event features and smoothing strengths. Within each training history it adapts on the first third and predicts opportunity anchors in the next third, then adapts on the first two thirds and predicts the last third. The objective is mean binary log loss with equal weight per person. Only the winning feature names, smoothing strength and validation loss are retained in the recipe.
2. The inner loop estimates smoothed opportunity probabilities for each feature combination from that person's entire training history. In parallel with this statistical gate, the model summarizes their annotated needs, deliverables and matching criteria into a personal guide. No other person's examples are included in that prompt.
3. At replay time, windows scoring at least the person's overall smoothed base rate reach the model. Unseen feature combinations receive the base rate. A history with no positive examples stays silent. The model uses the guide, live chat, earlier messages and prior offers to decide what to propose. The UserSense judge grades the resulting offers.

This is a small empirical model-selection approach to meta-learning. Only the gate fitting recipe is optimized across tasks. The guide generator uses a fixed prompt. Anchor prediction is a proxy for reward, and multiple anchors can refer to the same opportunity. Testing later windows for the same people measures temporal generalization. Testing the frozen recipe on a new person's history and future windows measures adaptation to an unseen person.
