# QA C, Ops B and QA D experiments

Run from `eval/usersense` in the UserSense environment. Create a private run directory and config as shown in [the transfer instructions](README.md). Set `NV_INFERENCE_API_KEY` or pass `--env-file` to each command. The model and judge receive private data. Keep all outputs, including example banks, under the private run directory.

```bash
export PYTHONPATH="$PWD/src"
umask 077
for person in qa_c ops_b qa_d; do
    root="$run/$person"
    python experiments/teamily/general_run.py "$run/config.json" "$person" "$root/general" || exit 1
    python experiments/teamily/selective_run.py "$root/general" "$person" "$root/selective" || exit 1
    python experiments/teamily/example_run.py "$root/selective" "$person" "$root/examples" || exit 1
done
```

Use a new directory for changed code or config. The three personas use the same chronological boundary. Each has its own training decisions, fresh test memory and separately verified scores. The runners preserve the original SQLite-freehand interface, query budget and UserSense grading. Some policies make additional model calls for review, so inference cost can differ.

1. **General and review** run two first-half trials. QA C identifies missing work in conversations involving QA C. Ops B checks proposed tasks independently. QA D retrieves earlier evidence from relevant channels. Review adds a prompt asking what material work remains after accounting for other people’s actions. The runner ranks by reward, then accepted offers, then fewer offers. A tie keeps the earlier candidate. It freezes the winner and tests it.
2. **Selective** adds a third candidate informed by training errors. QA C checks role and message attribution. Ops B keeps specific tasks intact and uses a veto on broader cases. QA D combines incident rules with checks for missed assignments, decisions and handoffs. The runner ranks all three by the same rule and reuses the original test if its winner stays the same.
3. **Examples** is a separate experiment on top of the selective policy. It takes the first accepted and first rejected task per training window in selective, review, general order. It checks the ledgers against that persona’s first half before fitting. A final reviewer can veto a draft. During training replay only earlier windows supply examples. During the test the example bank is fixed. The selective prompts themselves were developed using first-half information, so the training score is in-sample.

Read `results.json` in each output folder for rewards, offer counts and paths to verified trial artifacts. The example experiment reruns the whole agent, so sampling and feedback can change the drafts. A change in test reward cannot be attributed solely to the final reviewer. These periods have been evaluated in earlier experiments. Use fresh episodes for an independent estimate.
