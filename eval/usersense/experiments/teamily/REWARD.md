# Optimizing a policy generator on replay reward

Use the environment and private config in [README.md](README.md). Run from `eval/usersense`. The inference endpoint receives chat history, training examples and development judge feedback. Use a separate output directory for each experiment.

```bash
python experiments/teamily/reward_fit.py "$run/config.json" "$run/reward" \
  --people ep02_manager_a ep03_qa_c ep04_ops_b --workers 9
python experiments/teamily/reward_report.py "$run/reward"
```

The report command rechecks completion and stored judgments offline. Add `--previous /path/to/previous/meta/run` to compare results on identical test cases. The output is `comparison.md`.

## Procedure

1. Use one global development boundary (`--boundary`, default 259200000000000 ns, start of day 4) before the test cutoff in the config. Derive a routing feature and smoothing strength from the early histories using the [original learner](META.md).
2. Fit one policy per person per candidate on the early period. Compare the original learner and four combinations of guide instructions, evidence requirements, history retrieval and task wording. Each combination uses the same early routing parameters. Recent retrieval includes up to 60 human messages in 12 prior windows. Channel retrieval includes up to 40 messages from currently relevant channels including bot results.
3. Freeze each batch and replay the middle period. Rank by sum of UserSense reward across the cohort, then more accepted offers, then fewer offers, then candidate order. Feed the leader's offers, judgments and missed issues to the model for one shared instruction revision. Compare all six on the same development windows. These scores are used for tuning.
4. Save the winner in `recipe.json`. Retain the winning hyperparameters and regenerate each person's guide and routing probabilities using the full pre-test period. Hash the three policies before replaying the second halves. Results are under `results.json`, with the development search in `selection.json`. The model and judge are stochastic. Invalid trials can retry up to three times. Resume interrupted runs with the identical command and unmodified artifacts.

## Apply the learned procedure to another person

```bash
python experiments/teamily/reward_fit.py "$run/config.json" "$run/new-person.json" \
  --recipe "$run/reward/recipe.json" --train-case /path/to/person/training/case.json
```

Provide only that person's training case in the annotated UserSense Teamily format. Use `python experiments/teamily/reward_agent.py "$run/new-person.json"` in the SQLite-freehand harness for recipes with a generator. If the original learner wins, use `meta_agent.py` instead. The shared recipe contains no peer policy files. Its instructions can reflect cross-person development feedback. The experiment measures future windows for the same cohort. An independent estimate of adaptation requires additional users or new time periods.
