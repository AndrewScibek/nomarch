# Check the live dashboard

[Dashboard](../README.md) · [Generated data](use-cases.md) · [Operator guide](operations.md)

## Run the application examples

Use the [four commands](../../examples/README.md) from the repository
root. Each starts a temporary server and UI on loopback. Open the
printed URL, then press Ctrl+C to stop both.

Start with `make signup`. Select the UUID in **Loss reports** and open
**Service map**. The schema and welcome email arrived. The role grant
is missing. In `make webhook`, the missing ticket confirmation belongs
to the alert that stayed in the queue.

## Follow four release attempts

```sh
make release-demo
```

The dashboard opens on `k8s-rollout`. Select the UUID and choose
**Look up this UUID**. This is attempt 3. Tests and packaging passed,
but the route served v41. Paste the fourth UUID from the terminal.
All three stages completed for that attempt.

<img src="uuid-lookup.png" width="490" alt="UUID lookup shows two completions followed by a missing route check.">

The [release replay](../../docs/release-path.md) checks all nine
reports against the server log. To follow the same release from an
alert, use the [Grafana guide](../../docs/grafana-demo.md).

## Check the dashboard

Run `make build` once from the repository root before the checks below.
Each uses Python 3.9+ with SQLite. Omit `--keep-open` to verify and exit.
Use `make smoke` to check all eight configured pipelines.

### Trigger a real capacity rejection

```sh
python3 -B ui/checks/live.py --show-limit --keep-open github-checks
```

In **Overview**, change **Throughput** to **Intake issues** and select
the bar. The three-ID request received HTTP 503 because only two IDs
fit. The next batch fits. One of its IDs later misses `python-passed`.
Only the admitted IDs can produce reports.

<img src="limit.png" width="490" alt="One batch was refused at the configured ID limit.">

## Compare three tracking windows

```sh
python3 -B ui/checks/live.py --capacity --keep-open
```

Open **Pipelines** → **Capacity** within a minute. Each pipeline has four
completed IDs. The rollout window is full, signup has spare slots and
GitHub Actions has no configured limit. Completed IDs still occupy
[slots](operations.md#compare-id-capacity) until expiry.

## Check the size of a batch

```sh
python3 -B ui/checks/live.py --batches --keep-open
```

**Pipelines** → **Batches** shows 36 check-ins in 12 requests.
Open [Time breakdown](operations.md#count-batches-over-a-processing-time).
The bands should total 12. In **Loss reports**, one alert lacks
`effect-committed`. The consumer reported the first alert twice.

![Webhook run with 12 batches and one missing confirmation.](batches.png)

## Compare two Nomarch instances

```sh
python3 -B ui/checks/two_instances.py --keep-open
```

Two signups appear to lack `owner-access`. Select **Both logs**.
One UUID remains. Its owner check reached another tracker.
The second signup has no such check in either log.

![One of two signups also appears in the second report file.](two-logs.png)

Keep each UUID on the [same tracker](../../docs/routing.md).
See [Compare loss reports](operations.md#compare-loss-reports)
to use your own files.

## Verify an interaction

- Change the range and sort by **Incomplete**. Select a pipeline and
  check that the plot and losses follow it.
- Pause one tab. Confirm that another keeps updating.
- Focus the chart and use the arrow keys to inspect a point.

For alternate checkouts, pass `--nomarch PATH` and `--examples PATH`
to [the live checker](../checks/live.py).
