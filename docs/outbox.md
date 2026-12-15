# Retry a check-in without reopening a ticket

[Docs](README.md) · [Webhook example](use-cases.md#webhook-delivery) · [Run the code](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/use-cases/outbox.py)

The runnable files are in the [private examples checkout](README.md#run-the-examples).
Start the commands below in the `nomarch` directory.

A help desk opens a ticket for each incoming alert. A worker commits
the ticket, reports success to Nomarch and stops before saving the
acknowledgement. When it comes back, should it open the ticket again?

The application can answer from its own database. A ticket exists and
its check-in is still pending. The worker can resend the UUID without
touching the ticket.

## Run four alerts locally

From the repository root, use a stable Rust toolchain and Python 3.9+
with `sqlite3`.

```sh
cargo build --release --locked
python3 -B ../nomarch-examples/examples/use-cases/outbox.py
```

The example starts one Nomarch process on a free loopback port. It
uses a temporary SQLite file, a queue in memory and the
[webhook configuration](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/use-cases/config.json) with a
two-second window and a two-ID limit. It verifies the tickets, pending
rows, report lines and Prometheus counters, then removes the temporary
files. No broker or Prometheus server is required.

## A and B survive a sender restart

For each alert, the [inbox](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/use-cases/webhook.py) assigns
a UUID once per provider delivery. A ticket can use that UUID only once.
A SQLite trigger adds a pending report to the **outbox**, a table the
sender reads after the transaction commits.

```sql
CREATE TRIGGER on_ticket AFTER INSERT ON tickets BEGIN
    INSERT INTO outbox VALUES ('effect-committed', NEW.attempt);
END;
```

If the transaction rolls back, the pending row rolls back with the
ticket. On success, the reporting worker can send both UUIDs for
`effect-committed` in one HTTP request. It holds no database transaction
open while waiting for a response.

![The worker reads two pending rows, sends both UUIDs and stops after HTTP 200. After restarting, it sends those same UUIDs and deletes the two rows. Two tickets and two completions remain.](diagrams/outbox.svg)

To simulate a restart, the example closes both connections after the
first successful `effect-committed` request, then reopens them in the
same Python process. A fresh database connection finds both pending rows.
The second POST arrives inside the same tracking window. Nomarch counts
two updates. Each UUID still has one completion.

**HTTP 200** returns `{}`. It acknowledges the batch. Use the application
database to check the business result and Nomarch's counters or logs to
check completion. An acknowledgement alone cannot tell you whether
every worker has finished.

## C and D hit the ID limit

A and B still occupy both slots. The next two alerts are already in
the inbox when the sender tries to report `persisted`. Nomarch rejects
the entire batch with HTTP 503, `Retry-After: 1` and the error
`pipeline event limit reached`.

The sender leaves C and D in the outbox. It waits one second before
each retry and allows up to three retries. Once A and B expire, the
same two UUIDs fit. Both alerts enter the queue. The consumer opens
a ticket for C, then stops with D still waiting.

| Alert | Check-ins Nomarch saw | Result |
| --- | --- | --- |
| A and B | One `persisted`, one `published` and two `effect-committed` per alert | Two tickets and two completions |
| C | All three steps once | One ticket and one completion |
| D | `persisted` and `published` | Missing `effect-committed` at expiry |

The last line should read `Verified 4 IDs, 9 updates, 3 tickets, 3
completions and 1 incomplete delivery.` The seven accepted requests
contained 13 observations. The rejected requests incremented
`nomarch_limit_rejected_total` without adding IDs or updates.

The outbox ends empty even though D is incomplete. The sender delivered
every check-in it had. Look in the queue and the ticket consumer for
D's UUID.

## Adapt the pattern to a service

- Store pending reports beside the state they describe. Keep the
  delivery key, ticket text and customer details in your application.
  The request contains the pipeline, service and UUIDs.
- Group by destination, pipeline and service. Bound batch size and wait
  time. A large batch may never fit the [configured limit](capacity.md).
  [Batching measurements](performance.md#small-requests) show why it is
  worth measuring the tradeoff on your own traffic.
- Treat explicit rejection differently from a lost response. C and D
  can wait because neither UUID has been admitted. A disconnected
  client may have sent a request that succeeded. Keep the original
  UUIDs and check the [deadline](operations.md#deadlines-and-retries).
  A late retry can start another window.
- The example uses one sender and a simulated broker. With multiple
  senders, coordinate which rows each one claims. Track pending count,
  age and failed deliveries separately. If the first observation never
  reaches Nomarch, it has no ID to expire.

Run the [failure tests](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/use-cases/test_outbox.py) with
`python3 -B -m unittest discover -s ../nomarch-examples/examples/use-cases -p test_outbox.py`.
They cover rollback, duplicate delivery, a lost HTTP response and an
exhausted retry budget.
