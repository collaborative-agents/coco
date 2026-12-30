# Manager A action register

Use the UserSense environment, credentials and private run directory described in [README.md](README.md). Run from `eval/usersense`. Data and model responses stay in the run directory and prompts go to the configured inference endpoint.

```bash
python experiments/teamily/ledger_run.py "$run/config.json" "$run/ledger"
python experiments/teamily/ledger_extend.py "$run/ledger"
```

The first command fits three priority thresholds and two variants that ask the Manager A assistant to review unresolved items. It replays the best of those five on the later period. The second command adds two stricter evidence filters. It selects among all seven by total training reward, then accepted offers, then fewer offers, then original order. It evaluates the winner or reuses the first evaluation if the winner was unchanged. See `ledger/evidence/frozen.json` for selection and `ledger/evidence/results.json` for the final results. The later period starts with an empty register. The two evaluations use independent inference when different policies win.

## How it works

1. For each incoming activity, Luna sees the new messages, recent chat in the relevant channels, all unresolved items and recently closed ones. The model proposes updates with a current message as evidence. It can record questions, assignments and conflicting directions, update ownership, record acknowledgment or close resolved work. Model judgments may be wrong, particularly when discussions overlap or a reply only partially addresses the question.
2. The SQLite database stores current state and the updates that produced it. The activity counter excludes feedback events so extraction is independent of the offers emitted by each variant. Cached extraction uses the model and prompt. The recorded comparison also reused the first completed training extraction via an archive indexed by cumulative message history. Only the training side uses that archive. No test decisions, outcomes or grading labels enter the tracker.
3. The priority variants use the tracker proposal and suppress repeats by item ID. The hybrid variants use the register as background for a separate decision call, along with recent conversations and prior offers. These variants rely on the model to recognize repeated offers. The direct and escalation variants also require specific evidence before a register update can independently trigger a review. They retain the earlier scoped Manager A rules.
4. Within each trial, inspect `agent/observations.sqlite` for the current register in `items` and the event history in `changes`. The `seq` field is the one-based activity number in that split. The judge's decisions are in `decisions.jsonl` beside the agent directory. To inspect the timeline, run this query against the agent database.

```sql
SELECT c.seq, c.item, i.kind, c.state, c.source, c.evidence
FROM changes AS c JOIN items AS i ON i.id = c.item
ORDER BY c.seq, c.rowid;
```

The five original test opportunities have been examined in earlier experiments. This is a repeat evaluation on known conversations. For an independent estimate, use a later untouched episode and freeze the instructions first.
