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

## Where would I use it?

Run `make examples` to [find a use case](examples/README.md#find-an-example)
from your checkout. Try `python3 -B examples/find.py --no-build gha`
for GitHub Actions examples you can explore without a runner.

- **[Design a check](docs/check-builder/README.md)** with 16 editable
  examples. Skip a service or send a check-in twice, inspect the predicted
  report and save your own configuration. The [builder](docs/check-builder/index.html)
  works offline.
- **[Investigate six incidents](docs/incidents/README.md)** without a
  build. Save the [recordings](docs/incidents/explore.html), open the
  file in a browser and compare each item before and after the repair.
- **[Watch a live room change](docs/incidents/room-change.md)** with
  `make room-change`. Both screens receive the update, then an older
  reply sends the lobby back to the original room.

| What you hear | What to track |
| --- | --- |
| “Why did the lead change after voting closed?” | [Move the stage display time in an encore poll](docs/encore/README.md). Two taps arrive at the counter late. A third could still tie the score. |
| “I moved the meeting. Why did I get two reminders?” | [One UUID per calendar edit](docs/incidents/meeting-moved.md) shows which old reminder stayed in the queue. |
| “Why did only one team get the release notes?” | [Trace a delivery across Python, Node.js and Go](docs/announcements.md) and catch the workspace skipped as a duplicate. |
| “The pass rate stayed the same. Can we ship search?” | [Compare two search versions](docs/search-upgrade.md). One finds Résumé clinic and breaks exact matches for C++. |
| “The turntable arrived. Where are the speakers?” | [One UUID per box](docs/incidents/split-shipment.md) reveals a scan skipped between two pages of results. |
| “Seven tests passed. Did the export tests even run?” | [Compare a GitHub Actions plan with the test IDs that passed](docs/incidents/ci-shards.md). |
| “All the Pods are ready. Why do we still serve old settings?” | [Check the file and the running application](docs/incidents/config-reload.md) for each replica. |
| “Four Jobs succeeded. Why is the bike map stale?” | [Compare scheduled times with the maps each Job produced](docs/bike-map.md). |
| “Cleanup passed. Where did the reopened PR's preview go?” | [Compare the GitHub Actions result with the Kubernetes namespace UID](docs/preview-cleanup.md). |
| “The release is green. Why do I still see yesterday's site?” | [Follow one release](docs/release-path.md) from GitHub Actions through packaging to the version served by Kubernetes. |

[Reproduce an incident and try the fix](docs/incidents/README.md),
from a [missing hour of radio plays](docs/incidents/repeated-hour.md)
to a [podcast that goes silent in mono](docs/incidents/podcast-mix.md).
Or [browse eight application examples](docs/use-cases.md) for SaaS,
microservices, CI/CD, GitHub Actions and Kubernetes.

## Open the dashboard

With just Go 1.23+, run `(cd ui && go run . -demo)` and open
[the dashboard](http://127.0.0.1:18082). Choose **Demo examples**
to investigate 15 generated reports. Start with
[two Kubernetes rollouts](ui/docs/use-cases.md#compare-two-rollouts)
that call for different first checks.

### Send real check-ins

With stable Rust, Go 1.23+, Python 3.9+ with SQLite and Make, run this
from the repository root.

```sh
make demo
```

The demo builds the server and [dashboard](ui/README.md), sends real
check-ins for eight applications on loopback and prints a local URL.
Open **Loss reports**, select `tenant-onboarding` and find the signup
that missed `owner-access`. Press Ctrl+C in the terminal to stop both
processes. The [walkthrough](ui/docs/walkthrough.md) includes the
individual commands.

Already have the Grafana and Prometheus binaries? Use
[`make grafana-demo`](docs/grafana-demo.md) to investigate three alerts
that are still firing after a successful deployment. The example runs a
temporary copy of each service on loopback.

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

The [duck race](examples/duck-race) includes a four-second configuration
and a sender. Start at the repository root in a fresh terminal.

```sh
cargo build --release --locked
server="$PWD/target/release/nomarch"
cd examples/duck-race
NOMARCH_BIND=127.0.0.1:18080 "$server"
```

In a second terminal at the repository root, run the example with `curl`
and a POSIX shell.

```sh
examples/duck-race/send.sh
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

- [Documentation](docs/README.md) explains the use cases.
  [The examples](examples/README.md) include the simulator, Python client
  and GitHub Actions template.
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
- [Nomarch Bench](bench/README.md) exercises both pipelines in the
  [benchmark configuration](examples/config.json).

## Work in this repository

| Directory | Purpose | Command from the repository root |
| --- | --- | --- |
| [src](src) | Rust server and event tracker | `make server` |
| [ui](ui/README.md) | Read-only Go dashboard | `make dashboard` |
| [examples](examples/README.md) | Senders, scenarios and monitoring files | `make smoke` |
| [bench](bench/README.md) | Goose load generator and Linux measurement scripts | `make bench` |
| [docs](docs/README.md) | Application guides, diagrams and measured results | [Browse the guides](docs/README.md) |

`make build` builds the server and UI. `make test` runs the Rust, Go
and Python test suites. `make smoke` checks eight scenarios against
the server and dashboard, then exits. Run all three commands from the
repository root. Each component has its own dependency files, so a
server-only build still needs just Cargo.
