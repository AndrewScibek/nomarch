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

Open [the dashboard](http://127.0.0.1:18082) and choose **Demo examples**
beside the page title. Start with **Workspace signup**. The owner got
the welcome email but can't invite anyone. Choose **Open loss report**
and **Service map**. The mailer checked in for that UUID. The worker
that grants owner access didn't.

The [eight investigations](docs/use-cases.md) cover 15 reports. Try
[two Kubernetes rollouts](docs/use-cases.md#compare-two-rollouts)
to see when you would check the route and when you would start with
the new replicas. All the data in `-demo` comes from the UI itself.

To [run the scenarios against a real server](docs/walkthrough.md#run-the-application-examples),
use the [server](../README.md) and [examples](../examples/README.md) in this checkout.
The check starts a temporary Nomarch instance and a matching dashboard.
You can also [investigate missed work and replay a fix](docs/walkthrough.md#investigate-an-incident)
with `make incidents` from the repository root.

- **Overview** plots check-ins and completed IDs per second. Open the
  **Throughput** menu to [find a burst of incomplete IDs or intake
  issues](docs/operations.md#find-when-a-problem-started). Hover over the
  chart or focus it and press the arrow keys. Use Home and End to jump.
  Select an **Incomplete IDs** bar to [inspect reports from those
  seconds](docs/operations.md#open-the-reports-behind-a-spike).
  Select an [Intake issues bar](docs/operations.md#explain-a-refused-batch)
  to see which pipelines had a full queue, hit an ID limit or lacked
  an admission decision. This works with metrics alone.
  Without a report file, the panel beside the chart shows totals since
  Nomarch started. Pick a pipeline to narrow those totals.
- **Pipelines** lists retries, expiries, queue pressure, rejected batches
  and processing latency. Switch to [**Batches**](docs/operations.md#compare-batch-sizes)
  to compare request rates with the number of check-ins each batch carries.
  Open [Time breakdown](docs/operations.md#count-batches-over-a-processing-time)
  to count how many took longer than 1 ms or another measured threshold.
  Follow [Size history](docs/operations.md#see-when-batches-shrink) to
  see when that number changed.
  Switch to [**Capacity**](docs/operations.md#compare-id-capacity) to
  find a full ID window even when all queues are empty. Select an ID
  refusal count to jump to the most recent affected bar.
  Choose [**Compare totals**](docs/operations.md#compare-totals)
  to check how much activity happened within the observed range.
  Select a name to see its services,
  [check what the server logs](docs/operations.md#check-what-nomarch-logs)
  and [estimate how many IDs fit](docs/operations.md#size-a-tracking-window).
  A server that reports its limit and window enables the calculator
  [without a local config file](docs/operations.md#where-the-limit-comes-from).
- **Loss reports** shows which services missed a check-in and
  [which ones missed it together](docs/use-cases.md#read-one-github-actions-report).
  Filter by service or exact combination, then search the matching UUIDs.
  The tab [reuses unchanged reports](docs/report-refresh.md) and keeps
  the time range moving as new samples arrive.
  Select an event to see its full mask or
  [trace a missing check-in](docs/use-cases.md#trace-an-export-on-the-service-map).
  With [UUID lookup](docs/operations.md#look-up-a-uuid) enabled, check
  which other stages completed under that same ID.
- **Connection** shows the last successful scrape, server totals and
  the report reader's status. [Compare CPU and memory](docs/operations.md#compare-cpu-and-memory)
  over the same range as a burst of events. For a skipped interval, select [**See why**](docs/operations.md#explain-a-gap)
  to check when it happened and what changed.

The URL fragment keeps the pipeline, time range, table, chart selection and
any pinned report interval. Search terms and individual IDs stay out of
the address. Pause holds automatic updates in
one tab. The collector continues sampling.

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
examples and exits after verifying the dashboard's counters and reports.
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
