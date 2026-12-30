# Manager A ranked and verified offers

Use the private configuration and environment described in [README.md](README.md). Start in `eval/usersense` with the UserSense environment activated. Configure the NV inference key or pass `--env-file`. The agent sends chat content and its own draft to the configured model. It never receives the evaluator's private annotations.

```bash
python experiments/teamily/verify_run.py "$run/config.json" "$run/verified"
```

To compare with a matching [register experiment](LEDGER.md), append `--reuse-ledger /path/to/register/run` when the previous run contains the training extraction archive and the evidence agent's test cache. This reuses only tracker extractions from the same model configuration and tracker code. The training archive is keyed by cumulative chat history. Later windows use a separate cache keyed by the exact tracker request, loaded after selection. Ranking, drafting, review and grading are run separately. No previous score files are used to choose the policy.

## Decision sequence

1. Update open questions, assignments, and conflicts from the latest window. Rank the current changes and channel-specific cues. A follow-up may clarify scope even when the register has no new entry. Drop resolved register items and previously offered IDs. Keep up to six candidates.
2. Give Luna the shortlist, current conversation, supporting history, recent register entries, and previous offers. It can wait or select one candidate and write a task. Only delivered messages are available.
3. Give a fresh Luna call the evidence, selected candidate and proposed task. It checks timing, scope, ownership, unanswered requests, corrections and duplication. A rejection suppresses the offer. A revision is restricted to that candidate and must pass another review. The cited current message must come from the selected channel. The reviewer is separate from the Sol evaluator.
4. Emit approved offers meeting the configured confidence threshold. Each threshold has its own offer history. Select by first-half reward, then accepted offers, then fewer offers. Exact ties prefer the first threshold in 2, 3, 4 order. The winner starts the second half with empty memory.

The runner stores the code hashes in `plan.json`, selection in `frozen.json` and verified scores in `results.json`. The second half has been examined in earlier development. Treat these as exploratory repeat measurements. The confidence levels are model estimates.

## Audit a decision

Open the relevant `agent/trace.sqlite` and inspect the events below in order. A missing draft means there were no eligible candidates. A draft with choice zero is an explicit decision to wait. Review records show the verdict, evidence source, confidence and rationale. The final task and Sol judgment are in the corresponding `decisions.jsonl`.

```sql
SELECT trigger_id, kind, data
FROM event
WHERE kind IN ('ranking', 'draft', 'review', 'revision', 'decision')
ORDER BY seq;
```
