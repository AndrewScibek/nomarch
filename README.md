# Nomarch

Nomarch tells you **which event missed which step**. Each worker sends a
UUID when it finishes its part. Nomarch reports success when all required
workers check in. At the deadline, it lists the missing ones.

## See it happen

Alex signs up for two workspaces. Both welcome emails arrive, but Alex
can only invite teammates in one workspace.

![Nomarch sees the schema and email checks for the second signup. The owner-access check is missing.](docs/diagrams/tenant-onboarding.svg)

Run the [signup](docs/use-cases.md#tenant-onboarding) from the repository
root with stable Rust, Go 1.23+, Python 3.9+ with SQLite and Make.

```sh
make signup
```

The terminal shows `Garden · viewer · missing owner-access`.
Open the printed URL, select the UUID under **Loss reports** and choose
**Service map**. Press Ctrl+C to stop.

[All four examples](examples/README.md) · [Webhook retries](docs/use-cases.md#webhook-delivery) · [GitHub Actions to Kubernetes](docs/release-path.md) · [Encore poll](docs/encore/README.md)

## Open the dashboard

With Go alone, run `(cd ui && go run . -demo)`. Open
[Nomarch UI](http://127.0.0.1:18082) and choose
[**Demo examples**](ui/docs/use-cases.md) to inspect generated reports.

Already using Prometheus? [Import the Grafana dashboard](docs/grafana.md)
or [trace a release alert](docs/grafana-demo.md).

## Run the server

Build with stable Rust. Start in a directory containing
[`config.json`](docs/operations.md#configure-the-process).

```sh
cargo build --release --locked
cd examples/use-cases
NOMARCH_BIND=127.0.0.1:8080 ../../target/release/nomarch
```

## Connect a service

When a worker saves a workspace, send the signup UUID.

```sh
curl -i http://127.0.0.1:8080/events \
  -H 'Content-Type: application/json' \
  -d '{"pipeline":"tenant-onboarding","service":"workspace-created","events":["cc748091-2d3d-47e8-8d34-0729f9ae56ff"]}'
```

`200 {}` means Nomarch accepted the batch in memory. Send the same UUID
from [the other workers](docs/use-cases.md#connect-your-own-workers)
to the [same instance](docs/routing.md). Retries inside the window
keep the [original deadline](docs/operations.md#deadlines-and-retries).

Keep the listener and logs private. Nomarch has no built-in login.
It starts tracking at the first check-in and forgets live IDs on restart.
Keep your own durable records for replay.

## How much does tracking cost?

In [eight loopback runs](docs/performance.md#reporting-missing-events),
100,000 IDs each missed one service. With individual loss reports on,
this build used **76% less CPU per check-in** and **46% less peak resident
memory** than the upstream snapshot. Batch size, deadlines and log speed
affect the result.

## Work in this repository

| Component | Command | Guide |
| --- | --- | --- |
| [Server](src) | `make server` | [HTTP API](docs/operations.md#http-api) |
| [Dashboard](ui/README.md) | `make dashboard` | [Investigate a loss](docs/investigation.md) |
| [Examples](examples/README.md) | `make examples` | [Choose what to track](docs/use-cases.md) |
| [Benchmarks](bench/README.md) | `make bench` | [Measurements](docs/performance.md) |

`make build` builds the server and dashboard. `make test` runs the Rust,
Go and Python tests. `make smoke` checks all eight configurations and exits.

[All docs](docs/README.md) · [Log settings](docs/log-output.md) · [Tracker design](docs/design.md)
