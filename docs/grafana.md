# Monitor Nomarch in Grafana

[Docs](README.md) · [Dashboard JSON](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/monitoring/nomarch.json) · [Prometheus example](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/monitoring/prometheus.yml) · [Metric definitions](operations.md#metrics)

The runnable files are in the [private examples checkout](README.md#run-the-examples).
Start the commands below in the `nomarch` directory.

Use the dashboard to find **which pipeline** is losing check-ins and
**when** it started. Then look in Nomarch's log for the affected UUIDs
and missing services. Event IDs stay out of Prometheus labels.
The [investigation guide](investigation.md) shows how to inspect that
same interval in the private Nomarch UI.
For an example that distinguishes one missed CI check from sustained
SaaS losses, [try the optional Prometheus alerts](alerts.md).

```mermaid
flowchart LR
    A[Workers] -->|POST /events| N[Nomarch]
    P[Prometheus] -->|Scrape /metrics| N
    N -->|Counter and gauge samples| P
    P -->|PromQL results| G[Grafana]
    N -->|UUID and missing services| L[Server log]
    G -->|Pipeline and time range| I[Investigation]
    L --> I
```

## Import the dashboard

If Prometheus already scrapes Nomarch, start here. Otherwise run the
[local example](#try-it-locally) first.

1. [Configure a Prometheus data source](https://grafana.com/docs/grafana/latest/datasources/prometheus/configure/)
   in Grafana. Set its scrape interval to match the actual target.
2. Save [`nomarch.json`](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/monitoring/nomarch.json) from
   `nomarch-examples`. In Grafana, open **Dashboards**, choose **New**, then
   **Import dashboard**. Upload the JSON and select the Prometheus data
   source. See [Grafana's import guide](https://grafana.com/docs/grafana/latest/visualizations/dashboards/build-dashboards/import-dashboards/)
   for folder and UID options.
3. Open **Nomarch pipeline monitor**. Choose a job and one instance.
   Select **All** pipelines or select a few to compare. The menus use
   labels on `nomarch_tracked_events`, so the first successful scrape
   must reach Prometheus before the options appear.

The dashboard uses [`$__rate_interval`](https://grafana.com/docs/grafana/latest/datasources/prometheus/template-variables/)
for rates and latency estimates. Short timespans with too few scrapes can
produce empty graphs. Process CPU and memory apply to the whole instance
even with one pipeline selected. These two panels use Linux process metrics.

## Try it locally

The following example runs on one machine with Grafana, Prometheus,
Python 3.9+ and a stable Rust toolchain. Use two terminals at the repository
root. The server and Prometheus listen on loopback. Use free ports so this
example has its own data and processes.

**Terminal one** starts a separate [Prometheus server](https://prometheus.io/docs/prometheus/latest/getting_started/)
with a fresh data directory. The sample scrapes `127.0.0.1:18081` every
15 seconds. The target will be down until the second command block starts.

```sh
promtool check config ../nomarch-examples/examples/monitoring/prometheus.yml
data=$(mktemp -d)
echo "$data"
prometheus --config.file=../nomarch-examples/examples/monitoring/prometheus.yml \
  --storage.tsdb.path="$data" --web.listen-address=127.0.0.1:9090
```

**Terminal two** builds Nomarch and runs the [use-case simulator](use-cases.md#run-the-examples)
for SaaS, GitHub Actions and Kubernetes. It starts its own Nomarch process
and sends generated IDs to that process. Leave this terminal open while
viewing the dashboard.

```sh
cargo build --release --locked
python3 -B ../nomarch-examples/examples/use-cases/simulate.py --monitor-seconds 180 \
  tenant-onboarding github-checks k8s-rollout
```

For this setup, use `http://127.0.0.1:9090` as the data source URL, import
the dashboard, and select **Last 5 minutes**. If Grafana runs in a separate
container, use an address the Grafana process can reach. The same applies
to the address Prometheus uses to reach Nomarch.

The simulator uses a 15-second observation window. It waits one window
before sending traffic, varies the pace every 30 seconds and leaves time
for final expiries and a scrape after traffic ends. Allow about four
minutes for the three-minute traffic example. After verifying the reports
it closes Nomarch. The target then goes down and the historical samples
remain available in Prometheus. Stop Prometheus with Ctrl+C when finished.

## What to look for

Each round creates two attempts per pipeline. One finishes, and the other
misses a required service. The final checkpoint receives a duplicate for
the successful attempt. Check-ins and completions start first. Incomplete
IDs appear a window later.

| If you see… | Inspect next |
| --- | --- |
| Check-ins continue while completions fall | Filter by pipeline. Match the time range to worker logs and delivery retries. |
| More incomplete IDs with a low queue | Inspect named loss reports. Check downstream work and the reporting client for that step. |
| Queue depth grows and queue-full responses appear | Check batch latency, CPU and stdout throughput. Slow report writes can hold up the processor. |
| The same check-in rate takes more batches per second | Compare **Check-ins per batch** with the sender's size limit and flush timer. |
| ID-limit rejections with a low queue | [Check the occupied slots](#why-can-an-empty-queue-reject-a-rollout). Completed IDs remain until expiry. |
| Expiries without a matching loss spike | Every live ID expires, including successes. Check the separate suppression and incomplete rates. |
| A [gap in Nomarch UI](investigation.md#a-gap-in-the-chart) while Grafana still shows traffic | Compare the two polling schedules and the exact job and instance. Check for a restart, a missed UI poll or a reset in one pipeline. |
| Blank processing percentiles | Check scrape health and the processed batch rate. There is no current percentile while idle. |

An unavailable reply can mean admission is uncertain. Follow the
[response guide](operations.md#responses) before retrying. Rates are
estimates over a time range. Use the individual reports for investigation
and a durable application record for reconciliation.

## Why can an empty queue reject a rollout?

A completed deployment still occupies one ID slot until its deadline.
A second report for the same rollout can fit when a new deployment
cannot. The **Pipeline snapshot** table shows the difference between
tracked IDs and queued batches for one instance.

To reproduce it, keep the [local Prometheus server](#try-it-locally)
running and let the simulator exit so port 18081 is free. From the
`nomarch` directory, run the [capacity exercise](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/use-cases/capacity.py).
It starts a temporary server and generates all check-ins locally.
No cluster, GitHub runner or SaaS account is required.

```sh
python3 -B ../nomarch-examples/examples/use-cases/capacity.py --monitor-seconds 60
```

Allow one 15-second scrape, refresh Grafana and select **All** pipelines
before the minute ends. Scroll to **Pipeline snapshot**. On narrow
screens, scroll the table sideways to see the logging columns.

![Grafana shows four IDs on each pipeline. The rollout is full with one refusal and no queued batches. Onboarding is at 10.81 percent. GitHub checks have no ID cap.](images/pipeline-snapshot.png)

- **k8s-rollout** has finished four deployments. All four slots are in
  use for a 75-second window. A fifth ID got HTTP 503. A repeated
  check-in for a known ID got HTTP 200. **ID limit refusals** counts
  rejected batches since process start, regardless of the time range.
- **tenant-onboarding** has the same number of IDs and 33 slots left.
  Its 90-second window and 37-ID limit apply only to this pipeline.
- **github-checks** keeps IDs for five minutes with no count limit.
  **Occupied** has no percentage. Completion logs are off, but a tagged
  batch can still [print its IDs](log-output.md).

The table reflects the latest scrape. An older binary can omit
[settings](capacity.md#confirm-the-running-settings). A missing column
or blank cell leaves the setting unknown. Only an explicit zero ID
limit means **Uncapped**.

The [UI capacity table](https://github.com/AndrewScibek/nomarch-ui/blob/master/docs/operations.md#compare-id-capacity)
answers a different time question. Its **ID refusals** column counts
batches refused during valid intervals in the selected range. Grafana
can still show the earlier refusal after the UI's range has moved past
it. [Compare both readings on one sample](investigation.md#why-can-one-dashboard-show-a-refusal-and-another-show-zero)
before deciding that one of the collectors missed an event.

To see a slot reopen, rerun the exercise without `--monitor-seconds 60`.
It uses a short window on a temporary port and verifies that the same
fifth ID completes after the first four expire. For a service that needs
to retry across restarts, see [the outbox walkthrough](outbox.md).

## Are senders filling their batches?

Select one pipeline and compare **Batches processed / s** with **Check-ins
per batch**. The second chart divides the check-in rate by the processed
batch rate over the same interval. It counts each retry and each service
observation. Batches rejected at admission contribute to neither count.
There is a gap when no batches were processed or too few scrapes arrived.

At 500 check-ins per second and 100 batches per second, the mean is five.
If your sender already caps batches at 64, raising that cap is unlikely to
help a steady stream that flushes every 10 ms. Look at the sender's flush
reasons and burst sizes. A longer wait can save CPU at the cost of slower
acknowledgements. The [batching measurements](batching.md) show both costs.

## Check the data directly

In Prometheus, evaluate `up{job="nomarch"}`. The local example should
return one while the simulator is running and being scraped. Confirm the
pipeline names and inspect recent incomplete events with these queries.

```promql
nomarch_tracked_events{job="nomarch"}
```

```promql
sum by (instance, pipeline) (
  rate(nomarch_events_incomplete_total{job="nomarch"}[2m])
)
```

If the menus stay empty, confirm the data source points to the same
Prometheus server, the selected interval includes a successful scrape,
and the target exposes `/metrics`. Keep the listener on a trusted network
and limit access to dashboards and logs.
