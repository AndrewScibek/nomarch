# Nomarch UI

A local, read-only dashboard for [Nomarch](../README.md).
Start with the check-in rate, find a pipeline with incomplete events, then
open a loss report to see its UUID and the missing workers. One collector
serves every open browser tab.

![The generated demo shows check-in rates, recent losses and eight pipelines sorted by incomplete events.](docs/overview.png)

## Try it without a server

Use Go 1.23 or later from `ui/`. The executable embeds the
web assets. There is no separate frontend build.

```sh
go build -trimpath -o nomarch-ui .
./nomarch-ui -demo
```

Open [the dashboard](http://127.0.0.1:18082) and choose
[**Demo examples**](docs/use-cases.md). Pick **Workspace signup**,
**Webhook delivery** or **Release**. Select **Open loss report** to
inspect the UUID and missing steps.

To send real check-ins on loopback, use the [local commands](../examples/README.md).

## Find a missed check-in

| View | Use it to |
| --- | --- |
| **Overview** | [Select a spike](docs/operations.md#open-the-reports-behind-a-spike) in incomplete IDs or [explain a refused batch](docs/operations.md#explain-a-refused-batch). |
| **Pipelines** | Compare [batch sizes](docs/operations.md#compare-batch-sizes), [processing times](docs/operations.md#count-batches-over-a-processing-time) and [tracking capacity](docs/operations.md#compare-id-capacity). |
| **Loss reports** | Filter by [missing services](docs/operations.md#interpret-the-counts), open the [service map](docs/operations.md#read-the-service-map) or [look up a UUID](docs/operations.md#look-up-a-uuid). |
| **Connection** | Check the collector, [CPU and memory](docs/operations.md#compare-cpu-and-memory) or [gaps in the chart](docs/operations.md#explain-a-gap). |

The address keeps your view and time range. Search terms and UUIDs stay
out of it. Pause stops automatic updates in one tab. The collector keeps
sampling.

## Connect a running Nomarch

Stop the demo with Ctrl+C. The minimum setup needs a Nomarch instance with
`GET /` and `GET /metrics`. Replace the address with your instance.

```sh
./nomarch-ui -nomarch http://127.0.0.1:8080
```

To see service names and individual loss reports, supply the matching
configuration and a local file containing the server's plain stdout.
Both files are optional.

```sh
./nomarch-ui -nomarch http://127.0.0.1:8080 \
  -config /path/to/config.json -reports /path/to/nomarch.log
```

If a UUID travels from your test jobs to a Kubernetes deploy, add
`-lookup` to search the primary log for completed and incomplete stages.
Try it with [four attempts to ship v42](docs/walkthrough.md#follow-four-release-attempts).

If workers report to multiple instances, [compare two logs](docs/walkthrough.md#compare-two-nomarch-instances)
to find signups that reached both. Use
[`-compare-reports`](docs/operations.md#compare-loss-reports) with
a second instance's local stdout file.

The UI listens on loopback and has no login. Other users with access to
the local listener can see the configured pipeline names, metrics and
enabled reports. Keep the listener, report file and configuration private.
The browser cannot change the source, trigger a replay or send events.

Already collecting Nomarch metrics in Grafana? Supply the dashboard URL
with [`-grafana`](docs/operations.md#open-the-same-range-in-grafana).
The link beside the page title opens the same pipeline and time range.
With an interval pinned, Grafana shows the surrounding time range.
An individual report links to its own pipeline without sending the UUID.

See the [live walkthrough](docs/walkthrough.md) for a two-UUID reproduction
and the [operator guide](docs/operations.md) for the data flow, measurement
rules, limits and troubleshooting.

## Development

```sh
go test ./...
go test -race ./...
go vet ./...
```

The tests use generated samples, temporary files and local test servers.
With both binaries built, `python3 -B checks/live.py` runs all eight
configurations and exits after verifying the dashboard's counters and reports.
Use `python3 -B checks/live.py --batches` to check the batch-size chart
against 36 webhook observations and one missing alert. It also compares
every processing threshold with the server's Prometheus histogram.
The [capacity check](docs/walkthrough.md#compare-three-tracking-windows)
compares a full rollout window, a signup pipeline with spare slots and
an uncapped GitHub Actions pipeline.
The [collector benchmarks](docs/collector.md) compare quiet and busy
polls across 2, 32 and 128 pipelines. The [refresh benchmarks](docs/performance.md)
measure the work behind each time range. The
[report benchmarks](docs/report-reader.md) measure
cached log reads and the cost of retaining the latest 500 losses.
Rebuild after editing `web/`. Follow the
[manual checks](docs/walkthrough.md#check-the-dashboard) or run the
optional [browser checks](checks/browser.cjs) with Node.js, Playwright
Core and its matching Chromium. With Go dependencies already cached,
these commands use a temporary directory for the test package.

```sh
tools=$(mktemp -d)
npm install --prefix "$tools" playwright-core@1.65.2
"$tools/node_modules/.bin/playwright-core" install chromium
NODE_PATH="$tools/node_modules" node checks/browser.cjs
```

The check starts a local demo on a free port, exercises desktop and
mobile layouts, verifies focus during live updates and checks a quiet
server fixture. It stops the demo and removes its binary on exit.
