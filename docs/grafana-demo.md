# Why is Grafana still showing three alerts?

The fourth [release attempt](release-path.md) served v42. The first
three each missed a different check. All three losses still fall inside
the [alert rule's](../examples/monitoring/alerts.yml) five-minute window.

## Run the release with Grafana

Use the [local tools](../examples/README.md) plus unpacked
[Grafana](https://grafana.com/grafana/download) and
[Prometheus](https://prometheus.io/download/). From the repository root,
point the command at your copies.

```sh
export GRAFANA_HOME=/path/to/grafana
export PROMETHEUS=/path/to/prometheus/prometheus
make grafana-demo
```

`GRAFANA_HOME` contains `bin/grafana` and `conf/defaults.ini`. The
[runner](../examples/monitoring/release_demo.py) starts temporary services
on loopback with anonymous Grafana viewing and no alert destination.
Allow about a minute after the build.

![Four bursts of check-ins and three loss peaks, one per release stage.](images/release-peaks.png)

1. Open the printed **Grafana** URL. Find the last peak under
   **Incomplete IDs by pipeline**. It belongs to `k8s-rollout`.
2. Choose **Inspect in Nomarch** → **Loss reports**. Open the rollout
   UUID. It matches attempt 3. The Deployment was ready but the probe
   read v41.
3. Choose **Look up this UUID**. Replace it with attempt 4's UUID
   from the terminal. All three stages completed.
4. In **Prometheus**, expand `NomarchCheckInMissing`. One rule fires for
   three pipelines. With no new losses, the alerts clear as the earlier
   attempts leave the window.

<img src="images/release-rollout.png" width="490" alt="Attempt 3 is missing route-verified. Open in Grafana links back to the same pipeline and time range.">

Press Ctrl+C to stop all four processes and remove the temporary data.
For your own installation, [import the dashboard](grafana.md) and
[set alert thresholds](alerts.md).
