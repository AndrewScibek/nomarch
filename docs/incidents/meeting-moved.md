# Why did I get two reminders?

[Incidents](README.md) · [Calendar worker](../../examples/use-cases/meeting_moved.py) · [Configuration](../../examples/use-cases/incidents.json)

The team moves three meetings from 09:00 to 10:00. Reminders should go
out 15 minutes before the new start time. The calendar looks right. The
scheduler still has exactly three jobs.

```sh
cargo build --release --locked
python3 -B examples/use-cases/incidents.py meeting-moved
```

Each edit gets its own UUID. A worker can cancel the 08:45 reminder
without scheduling the 09:45 one, or do the reverse. Which meeting will
have no reminder at all?

```mermaid
flowchart LR
    D["Design at 10:00"] --> DO["08:45 still queued"]
    D --> DN["09:45 queued"]
    L["Launch at 10:00"] --> LN["No reminder"]
    R["Rehearsal at 10:00"] --> RN["09:45 queued"]
```

| Meeting | Last three mask bits | What the report tells you to inspect |
| --- | --- | --- |
| Design | `101` | `old-cancelled` is missing. Find the pending job for the earlier revision. |
| Launch | `011` | `new-scheduled` is missing. Find the job for this edit before enqueueing a replacement. |
| Rehearsal | `111` | Both checks arrived. Only the 09:45 job remains. |

Read from the right. The first bit records `time-saved`, the next
`old-cancelled` and the third `new-scheduled`. The [example](../../examples/use-cases/meeting_moved.py)
queries SQLite by meeting and revision. A 09:45 job for Rehearsal
cannot satisfy Launch's check.

## Try the repair

```sh
python3 -B examples/use-cases/incidents.py meeting-moved --fixed
```

All three meetings now have just the 09:45 reminder. In this example
the calendar and the reminder queue share a database, so one transaction
can save the new time, remove the previous job and insert its replacement.
The [rollback test](../../examples/use-cases/test_incidents.py) forces the
last write to fail and checks that the original time and job both survive.

## When the scheduler belongs to another service

Store the edit UUID and the previous revision with a durable change
record. Have the scheduler confirm the change against its own pending
jobs. A [transactional outbox](../outbox.md) can keep a committed edit
from disappearing between the database and the worker.

The 60-second example window measures how quickly the **queue changes**.
The check says nothing about delivery at 09:45. A reminder already handed
to a sender could still go out. To test dispatch, start a separate check
near the due time and confirm the delivery result there.
