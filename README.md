# Nomarch

Nomarch tells you **which events missed a required step** in a distributed
pipeline. Each service sends the UUIDs it processed to one HTTP endpoint.
Nomarch reports a completion as soon as every required service has checked
in. At the deadline, it lists the missing services for each incomplete ID.

**Who finished the rubber duck race?** Ada and Bo splash into the pond
and float under the bridge. The finish sensor blinks twice. Both blinks
were Ada.

![The pond and bridge see Ada and Bo. The finish sensor sees Ada twice. Nomarch reports one finish and flags Bo as missing at the finish line.](docs/diagrams/duck-race.svg)

All three sensors counted two ducks. Only Ada crossed the finish line.
Nomarch matches the UUID on each duck to its sightings, so you know to
look for Bo. The same check can find a delayed job or a file that never
reached its destination.

Want a real application example? [Try eight use cases](docs/use-cases.md)
for SaaS, microservices, CI/CD, GitHub Actions and Kubernetes.

## Run the server

Use a recent stable Rust toolchain. Create your own
[`config.json`](docs/operations.md#configure-the-process) in the working
directory. The repository ignores this local file. Build and start
Nomarch from the repository root.

```sh
cargo build --release --locked
NOMARCH_BIND=127.0.0.1:8080 target/release/nomarch
```

## See it happen

For the race, use the [private examples checkout](docs/README.md#run-the-examples).
The four-second configuration lives with the sender. Run the following
from `nomarch` in a fresh terminal.

```sh
cargo build --release --locked
server="$PWD/target/release/nomarch"
cd ../nomarch-examples/examples/duck-race
NOMARCH_BIND=127.0.0.1:18080 "$server"
```

In a second terminal at the repository root, run the example with `curl`
and a POSIX shell.

```sh
../nomarch-examples/examples/duck-race/send.sh
```

The script waits for startup suppression to end, sends the six check-ins
shown above, then prints the [Prometheus counters](docs/operations.md#metrics).
On a fresh process you should see two new IDs, four updates, one completion,
one reported loss and no IDs left in the window. The server prints these
two event lines, shown here without timestamps or log prefixes.

```text
event id 550e8400-e29b-41d4-a716-44665544000a completed pipeline "duck-race" : 0b00000000000000000000000000000111
event id 550e8400-e29b-41d4-a716-44665544000b did not complete pipeline "duck-race" : 0b00000000000000000000000000000011 missing ["finish"]
```

Ada's UUID ends in `a` and Bo's ends in `b`. Read the last three bits
from right to left for the pond, bridge and finish. The photo checkpoint
is optional. Use Ctrl+C to stop the demo.

## Connect a service

Carry the same UUID from step to step. Each sensor acts as a service and
sends the IDs it saw. Try entering a third duck at the pond.

```sh
curl -i http://127.0.0.1:18080/events \
  -H 'Content-Type: application/json' \
  -d '{"pipeline":"duck-race","service":"pond","events":["cc748091-2d3d-47e8-8d34-0729f9ae56ff"]}'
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
- Send all check-ins for a given pipeline and UUID to the
  [same instance](docs/routing.md), including retries from other workers.
  Protect the listener and logs. There is no built-in authentication.

## How much does tracking cost?

In an [eight-run loopback comparison](docs/performance.md#reporting-missing-events),
100,000 IDs reached one service and missed another. With individual loss
reports enabled, the optimized build used **76% less CPU per check-in**
and **46% less peak resident memory** than the upstream snapshot. The test
includes expiry and verifies each reported ID. Batch size, traffic order,
deadlines and the speed of your log destination all affect the result.

## Learn more

- [Documentation](docs/README.md) explains the use cases and how to run
  the simulator, Python client and GitHub Actions workflow from the
  [private examples repository](https://github.com/AndrewScibek/nomarch-examples).
- [Configure and operate Nomarch](docs/operations.md) covers deadlines,
  optional services, memory limits, retry handling and PromQL.
- [Choose what to log](docs/log-output.md) shows which UUIDs you can
  see during a failed CI run and how to verify the running settings.
- [Monitor Nomarch in Grafana](docs/grafana.md) explains how to import
  the dashboard, configure Prometheus and generate sample traffic.
- [Find the delivery behind a spike](docs/investigation.md) follows a
  missed webhook from the dashboard to the UUID and the reporting worker.
- [How the tracker works](docs/design.md) follows a batch through the index,
  expiry queue and report writer.
- [Performance and upstream comparison](docs/performance.md) shows what
  changed from `badtuple/nomarch`, measured trade-offs and how to rerun the tests.
- [Nomarch Bench](https://github.com/AndrewScibek/nomarch-bench) exercises
  the two pipelines in the [benchmark configuration](https://github.com/AndrewScibek/nomarch-examples/blob/master/config.json).
