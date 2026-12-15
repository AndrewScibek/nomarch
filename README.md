# Nomarch

Nomarch tells you **which events missed a required step** in a distributed
pipeline. Each service sends the UUIDs it processed to one HTTP endpoint.
Nomarch reports a completion as soon as every required service has checked
in. At the deadline, it lists the missing services for each incomplete ID.

Suppose checkout, ledger and receipts each report two orders. The totals
agree. But receipts handled A twice and never reported B.

![Checkout and ledger report A and B. Receipts reports A twice. Nomarch completes A once and flags B for missing receipts.](docs/diagrams/orders.svg)

A UUID gives you a starting point for investigating a stuck order, a missing
warehouse update or a document that never reached the search index. A missing
check-in can point to either a failed worker or a failure to report its work.

## See it happen

Use a recent stable Rust toolchain. From the repository root, build the
server and start it with the [four-second demo configuration](examples/orders/config.json).
Nomarch reads `config.json` from its working directory.

```sh
cargo build --release --locked
cd examples/orders
NOMARCH_BIND=127.0.0.1:18080 ../../target/release/nomarch
```

In a second terminal at the repository root, run the example with `curl`
and a POSIX shell.

```sh
./examples/orders/send.sh
```

The script waits for startup suppression to end, sends the six check-ins
shown above, then prints the [Prometheus counters](docs/operations.md#metrics).
On a fresh process you should see two new IDs, four updates, one completion,
one reported loss and no IDs left in the window. The server prints these
two event lines, shown here without timestamps or log prefixes.

```text
event id 550e8400-e29b-41d4-a716-44665544000a completed pipeline "orders" : 0b00000000000000000000000000000111
event id 550e8400-e29b-41d4-a716-44665544000b did not complete pipeline "orders" : 0b00000000000000000000000000000011 missing ["receipts"]
```

The last three bits represent receipts, ledger and checkout. The optional
search service can be absent from either order. Use Ctrl+C to stop the demo.

## Connect a service

Carry the same UUID through the pipeline. After a service finishes its work,
post a batch for that service. For example, this checks a new order into the
demo's checkout step.

```sh
curl -i http://127.0.0.1:18080/events \
  -H 'Content-Type: application/json' \
  -d '{"pipeline":"orders","service":"checkout","events":["cc748091-2d3d-47e8-8d34-0729f9ae56ff"]}'
```

`200 {}` means Nomarch accepted the batch in memory. Every service can
retry with the same IDs during the window. Replays never extend the
deadline or produce a second completion. If a check-in is rejected, use
the [response guide](docs/operations.md#responses) to decide whether to retry.

## Is it a fit?

- Use Nomarch when the same ID travels through independent workers, queues
  or fan-out branches. Check-ins can arrive in any order.
- Send reports asynchronously when monitoring must stay off the critical
  path. Group IDs into batches to spread HTTP and logging costs across events.
- Keep a durable event store if you need replay or audit records. Nomarch
  keeps one live window in memory. A restart drops that state. An ID that
  never checks in anywhere is invisible.
- Send all check-ins for a given pipeline and UUID to the same instance.
  Protect the listener and logs. There is no built-in authentication.

## How much does tracking cost?

In an [eight-run loopback comparison](docs/performance.md#reporting-missing-events),
100,000 IDs reached one service and missed another. With individual loss
reports enabled, the optimized build used **76% less CPU per check-in**
and **46% less peak resident memory** than the upstream snapshot. The test
includes expiry and verifies each reported ID. Batch size, traffic order,
deadlines and the speed of your log destination all affect the result.

## Learn more

- [Configure and operate Nomarch](docs/operations.md) covers deadlines,
  optional services, memory limits, retry handling and PromQL.
- [How the tracker works](docs/design.md) follows a batch through the index,
  expiry queue and report writer.
- [Performance and upstream comparison](docs/performance.md) shows what
  changed from `badtuple/nomarch`, measured trade-offs and how to rerun the tests.
- [Nomarch Bench](https://github.com/AndrewScibek/nomarch-bench) exercises
  the two pipelines in the repository's [larger sample](config.json).
