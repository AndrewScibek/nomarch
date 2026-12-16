# Why is a release alert still firing after v42 shipped?

[Docs](README.md) · [Run the example](../examples/monitoring/release_demo.py) · [Follow the four attempts](release-path.md)

The fourth deployment works. The on-call engineer still sees three alerts.
Before rolling back, find out which attempt each alert refers to.

In this run Grafana shows **four bursts of check-ins** on the left and
**three bursts of incomplete IDs** on the right. Each attempt gets a new
UUID, even though all four attempts target v42. On the third try,
Kubernetes reports a ready Deployment while the route serves v41.

![Grafana shows a healthy scrape, four bursts of activity and a separate loss peak for GitHub checks, packaging and rollout. Admission problems stay at zero.](images/release-peaks.png)

## Start a disposable copy

Use stable Rust, Go 1.23+, Python 3.9+ and Make. For the two monitoring
programs, unpack [Grafana](https://grafana.com/grafana/download) and
[Prometheus](https://prometheus.io/download/) locally. These screenshots
use Grafana 13.3.2 and Prometheus 3.16.0 on Linux. To try the same
investigation with just Nomarch, use the [UI walkthrough](../ui/docs/walkthrough.md#follow-four-release-attempts).

From the repository root, point the command at your **unpacked files**.
`GRAFANA_HOME` contains `bin/grafana` and `conf/defaults.ini`.
`PROMETHEUS` points to the executable. Omit the exports if both programs
are already on your path and Grafana can find its distribution.

```sh
export GRAFANA_HOME=/path/to/grafana
export PROMETHEUS=/path/to/prometheus/prometheus
make grafana-demo
```

Allow about a minute after the build. The runner waits for a healthy
scrape, spaces the attempts five seconds apart and verifies the reports
and alerts. Leave the terminal open. It prints four UUIDs and three URLs
that belong to this run.

## Find the attempt behind the last peak

1. Open **Grafana** from the terminal. Check that **Prometheus scrape**
   reads **Up**. In **Incomplete IDs by pipeline**, read the three peaks
   from left to right. They belong to `github-checks`, `release-candidate`
   and `k8s-rollout`. The rate at the end can be zero because traffic has
   already stopped.
2. Choose **Inspect in Nomarch** above the graphs. In **Loss reports**,
   open the `k8s-rollout` UUID. It matches attempt 3 in your terminal.
   Both `applied` and `rollout-ready` arrived. The missing bit is
   `route-verified`.
3. Select **Look up this UUID**. Both earlier stages completed. Replace
   the ID with the fourth one from the terminal and press Enter. All three
   stages completed for that attempt. The earlier loss remains on file.
4. Close the lookup and choose **Open in Grafana** on the loss report.
   The new tab selects `k8s-rollout` on the same instance. It uses the
   [UI time range](../ui/docs/operations.md#open-the-same-range-in-grafana).
   Use the original terminal link to return to the short interval with
   all three peaks.

<img src="images/release-rollout.png" width="490" alt="The third attempt's loss report shows applied and rollout-ready as seen, route-verified as missing and links for UUID lookup and Grafana.">

| Attempt | What the application did | What to investigate |
| --- | --- | --- |
| 1 | The Python job failed. Packaging never started. | Check the test log for this run. |
| 2 | The published ZIP lacked `site.css`. | Inspect the downloaded archive, even if the build job succeeded. |
| 3 | The deployment was ready. The route returned v41. | Check which backend served the probe before restarting healthy Pods. |
| 4 | The probe read v42. | Confirm this is the attempt customers should be using. |

Nomarch records which check-ins arrived. The [test application](../examples/use-cases/release_path.py)
supplies the reason each probe withheld a check-in. It builds and downloads
real ZIPs and checks a local HTTP route. Tests, signing and Kubernetes
status are simulated. A failed probe in your own system could also mean
a timeout or a reporting problem. Keep the probe response with the
deployment record.

## Count the alerts

Open **Prometheus** from the terminal and expand `NomarchCheckInMissing`.
One rule is firing for three pipelines. The [rule](../examples/monitoring/alerts.yml)
checks every 15 seconds for an increase over the last five minutes.
Attempt 4 adds a completion. It cannot erase a previous attempt's loss.
With no new traffic the alerts clear as the earlier losses leave that
window. The original Grafana link keeps the incident interval selected.

An alert value like `1.015` can accompany one lost ID. Prometheus
[estimates the increase over the full interval](https://prometheus.io/docs/prometheus/latest/querying/functions/#increase).
For an exact count, the runner checks **27 check-ins, six completed
stages and three incomplete stages** against Nomarch's counters and log.
UUIDs stay out of the metric labels.

## Stop or repeat the exercise

Press Ctrl+C in the terminal. The runner stops its four processes and
removes its temporary data. To run the same checks and exit automatically,
use `make build` followed by `python3 -B examples/monitoring/release_demo.py`.

The exercise uses four temporary loopback listeners. Anyone with access
to those ports can view the synthetic data. The runner
[provisions](https://grafana.com/docs/grafana/latest/administration/provisioning/)
a dashboard copy with the **Inspect in Nomarch** link and
[anonymous Viewer access](https://grafana.com/docs/grafana/latest/setup-grafana/configure-access/configure-authentication/anonymous-auth/).
Its Prometheus has one scrape target and no notification destination.
For your own installation, [import the dashboard](grafana.md), set the
[alert thresholds](alerts.md) and enable [UUID lookup](../ui/docs/operations.md#look-up-a-uuid)
only where readers may see the underlying reports.
