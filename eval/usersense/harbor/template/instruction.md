Follow one person's recorded activity in chronological order. Assign each window
to a workflow and decide whether to offer a concrete task now or later. Keep
memory across days. An empty support list means silence.

The replay service is available at `http://replay:8000`. GET `/events` returns
`{"events":[...],"done":false}`. Process the events in order. POST one JSON
reply to `/reply` for the last event that expects a reply. A successful POST
returns the next batch. GET retrieves the current batch without advancing.
The final response has `done: true`; consume any feedback included with it.

- Reply to `start` with `{"type":"ready","in_reply_to":"start-1"}`.
- For each `activity`, reply with a `prediction` linked to its exact `trigger_id`.
  Introduce a workflow with an ID and goal, reuse the ID on returning to the
  same goal, omit the field to continue it, or send null for unknown.
- Consume `preference_feedback` without replying. It carries Accept or Reject for your preceding offer.
- A prediction might look like
  `{"type":"prediction","trigger_id":"<current ID>","workflow":{"id":"w1","goal":"Prepare the guide"},"support":[{"tasks":["Add the backup procedure"],"urgency":"can_wait"}]}`.

The Python models in `/app/usersense/models/events.py` define incoming events.
Use `/app/usersense/models/replies.py` for reply fields. Every activity counts
from the first window. Offer at most one support goal per window. The evaluator
judges the goal and its timing. You do not need to execute the task. Silence
produces no feedback. Workflow identity is reported separately.
