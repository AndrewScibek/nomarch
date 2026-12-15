# Find the delivery behind a spike

[Docs](README.md) · [Metrics](operations.md#metrics) · [Grafana](grafana.md) · [Nomarch UI](https://github.com/AndrewScibek/nomarch-ui)

The webhook publisher shows twelve deliveries. The ticket worker sent
twelve success reports. A customer still has no ticket.

The [webhook exercise](batching.md) creates that mismatch. A retry
reports the first delivery twice and the last delivery never reaches
`effect-committed`. The totals look right. Nomarch identifies the one
UUID that needs investigation.

## Start with the evidence you have

| Starting point | First check | What it tells you |
| --- | --- | --- |
| An alert for incomplete IDs | In Grafana, select one job, one instance and the affected pipeline. Compare the time of the spike with queue depth and rejections. | Whether the server was rejecting requests while the work was in flight. |
| A recent burst of losses | In Nomarch UI, open **Overview → Incomplete IDs**. Select a bar, then choose the missing service. | Which observed IDs expired in that interval without that check-in. |
| HTTP 503 with `pipeline event limit reached` | In [**Pipelines → Capacity**](https://github.com/AndrewScibek/nomarch-ui/blob/master/docs/operations.md#compare-id-capacity), select the **ID refusals** count, then press Enter. | Which interval saw the last ID-limit refusal, even if slots have since reopened. |
| A specific release attempt | With UUID lookup enabled, search the primary log for its UUID. | Which [release stages](release-path.md) logged completion or expiry for that attempt. |
| An empty report list | Check the scrape, log source, startup window and time range. Search the original server logs. | Whether any evidence is available to the dashboard. |

Grafana reads Prometheus history. The UI reads Nomarch directly and
keeps up to one hour of samples. The report list also needs a local
copy of Nomarch's stdout. UUIDs and missing service names stay out of
the metric labels.

## Reproduce the missing check-in

This exercise needs access to both private companion repositories.
Use a recent Rust toolchain, Go 1.23 or later and Python 3.9 or later.
Start in `nomarch`. Skip either clone if you already have that checkout.

```sh
git clone https://github.com/AndrewScibek/nomarch-examples.git ../nomarch-examples
git clone https://github.com/AndrewScibek/nomarch-ui.git ../nomarch-ui
cargo build --release --locked
cd ../nomarch-ui
go build -trimpath -o nomarch-ui .
python3 -B checks/live.py --batches --keep-open
```

The check starts its own server and UI on two free loopback ports.
It validates the reports and prints the dashboard URL. The process
uses synthetic UUIDs. It simulates worker reports without creating tickets.

1. Open the printed link. **Pipelines → Batches** shows 36 check-ins in
   12 batches. The sender sometimes flushed early, so the mean is three.
2. Check **Event counts**. There are 12 new IDs, 24 updates and 11
   completions. One ID expired incomplete.
3. Open **Loss reports** and select that ID. The report includes
   `persisted` and `published`. The missing service is `effect-committed`.
4. In a live incident, use this UUID to find the consumer attempt and
   inspect the committed ticket and the [pending report](outbox.md).
   If the ticket exists, retrying the business action can create a
   duplicate. Check the reporting path first.

Press Ctrl+C in the terminal to stop both processes and remove their
temporary files. The [UI walkthrough](https://github.com/AndrewScibek/nomarch-ui/blob/master/docs/walkthrough.md#check-the-size-of-a-batch)
includes the expected dashboard.

## Compare the same interval in Grafana

For a running deployment, [import the dashboard](grafana.md#import-the-dashboard)
and select the job and instance for the server you are investigating.
Copy that dashboard's URL. Supply it through `-grafana` when starting
Nomarch UI against that server. The [connection guide](https://github.com/AndrewScibek/nomarch-ui/blob/master/docs/operations.md#open-the-same-range-in-grafana)
covers selectors, permissions and URL handling.

Select a pipeline and range in the UI, then choose **Grafana**. The
browser opens the selected range ending at the last successful UI sample.
If you selected one loss bar, Grafana opens the surrounding range. The
link carries the pipeline name and time bounds. It leaves out UUIDs.

Compare the trend and the job and instance labels before comparing
numbers. Prometheus estimates rates across its scrape intervals.
Nomarch UI uses counter changes between valid adjacent samples.
A few requests can therefore fall into different intervals.

### Why can one dashboard show a refusal and another show zero?

Check the job, instance and pipeline first. Then match the **time
basis**. Grafana's [pipeline snapshot](grafana.md#why-can-an-empty-queue-reject-a-rollout)
reads the latest counter. The UI chart counts changes observed in
its current range. In **Pipelines → Event counts**, choose
[**Compare totals**](https://github.com/AndrewScibek/nomarch-ui/blob/master/docs/operations.md#compare-totals)
to see both on the same sample.

We started the UI after three pipelines each completed four IDs. A
fifth rollout had already hit its ID limit. The next two tenant signups
finished after the UI connected. For all pipelines together, the UI
had two seconds of observations in its five-minute range.

| What we checked | Observed in range | Since server start |
| --- | ---: | ---: |
| Check-ins | 8 | 49 |
| Completed IDs | 2 | 14 |
| Processed batches | 4 | 15 |
| Batches refused at the ID limit | 0 | 1 |

Filtering to `k8s-rollout` showed zero recent check-ins and thirteen
since start. Four IDs reached all three services and one service
retried a known ID. The refused batch added no check-ins. To time the
refusal, use Prometheus samples that cover that earlier period or
the sender's HTTP log. The startup counter alone cannot timestamp it.

## A gap in the chart

Suppose the ticket team sees no check-ins on part of the chart even
though the workers were running. Start with the **observed** duration
in the header. An empty interval can mean the UI could not measure how
many check-ins arrived.

![The counter climbs from 100 to 110. A poll fails. It reads 150 and then 155 after recovery. Ten plus five check-ins over two valid five-second intervals give 1.5 check-ins per second.](diagrams/sample-gap.svg)

In this [tested example](https://github.com/AndrewScibek/nomarch-ui/blob/master/gaps_test.go),
the UI polls every five seconds. At ten seconds the poll fails.
When the next good reading arrives, the counter has advanced from
110 to 150. The range calculation skips the 40 check-ins and the
ten seconds spanning that interruption. It counts the first five
seconds and the last five. **Since Nomarch started** still shows 155.

Choose **See why** beside the skipped interval count to inspect the
[six most recent gaps](https://github.com/AndrewScibek/nomarch-ui/blob/master/docs/operations.md#explain-a-gap).
Each entry shows the times on either side of the gap. A restart, a
missed poll and a counter that decreased warrant different checks.

- If the collector missed a poll, look at the same time on the
  [Grafana dashboard](grafana.md). Prometheus polls Nomarch separately
  and may have a good sample.
- If one pipeline disappeared or its counters reset, select a healthy
  pipeline. It can still have a valid rate for that interval even when
  the combined chart skips it. A [worked counter reset](https://github.com/AndrewScibek/nomarch-ui/blob/master/docs/intervals.md#why-checking-the-middle-matters)
  shows how a drop to zero and a quick recovery can disappear when
  you compare only the first and last readings.
- If you need to know whether a particular ticket exists, use the
  worker's durable record. The report file has its own timestamps and
  can include an expiry during a gap in the metrics.

For a local status display that only needs counts, the UI's
[summary endpoint](https://github.com/AndrewScibek/nomarch-ui/blob/master/docs/operations.md#local-endpoints)
returns the same observation times, gaps, rates and pipeline rows
without the chart data. It reads the UI's existing samples. The
Nomarch server continues to expose [Prometheus metrics](operations.md#metrics).

## What a missing check-in can mean

Losses are timestamped when Nomarch reports expiry. Look back at least
one tracking window to find the original work. A five-minute window can
turn a problem at 10:00 into an alert shortly after 10:05.

Check the worker's outcome, its attempt to submit the report, and the
[HTTP response](operations.md#responses). If two healthy instances each
list different missing steps for one UUID, check [instance routing](routing.md).
If no service reported the ID at all, Nomarch had no window to expire.
Use the application's record of expected work to find that case.

The UI retains at most 500 recent loss reports. An optional exact lookup
reads up to 2 MiB from the end of the primary log and returns up to 32
matches. A missing lookup result can mean the lines have rotated away or
completion logging was disabled. Keep the original application record
and server logs for investigations beyond those limits.
