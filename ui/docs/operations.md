# Operating Nomarch UI

[Quick start](../README.md) · [Demo investigations](use-cases.md) · [Live walkthrough](walkthrough.md)

## Data flow

```mermaid
flowchart LR
  N[Nomarch] -->|Health and Prometheus samples| C[One collector]
  N -->|stdout| L[Optional local file]
  L -->|Named loss lines| R[Latest 500 reports]
  L -->|Optional exact UUID lookup| V
  C --> H[One hour in memory]
  F[Optional config.json] -->|Service order and limits| V[Read-only dashboard]
  H --> V
  R --> V
  L2[Optional second stdout file] -->|Same pipeline and UUID| R
  V -->|Loopback HTTP| B[Browser tabs]
```

A collector requests `GET /` and `GET /metrics` from the configured base
URL once per interval. It checks the service identity and health before
reading metrics. It rejects redirects, invalid responses and incomplete
scrapes. Browser refreshes read a snapshot from the UI. They never cause
additional requests to Nomarch.

When the pipeline bytes match, the [collector](collector.md) reuses
their decoded values and still checks the current process metrics.
See [refresh costs](performance.md) for the work each browser tab adds.

## Startup options

| Flag | Default | Purpose |
| --- | --- | --- |
| `-nomarch` | `NOMARCH_URL` | Fixed HTTP or HTTPS base URL. A path prefix is allowed. Omit credentials, query parameters and fragments. |
| `-listen` | `127.0.0.1:18082` | Loopback host and port for the dashboard. Use port zero to choose a free port and read the address at startup. |
| `-interval` | `5s` | Time between collection attempts, from `2s` to `1m`. Each attempt has at most five seconds or one interval, whichever is shorter. |
| `-config` | Off | Read the matching server configuration at startup for pipeline limits, service order, dependencies and [logging settings](#check-what-nomarch-logs). Restart the UI after changing the file. |
| `-reports` | Off | Follow a regular local file containing Nomarch's plain stdout for the loss list. |
| `-lookup` | Off in live mode | Let local users look up completions and losses by exact UUID in the primary `-reports` file. |
| `-compare-reports` | Off | Compare the primary `-reports` file with a second local Nomarch stdout file. Use a separate file per instance. |
| `-grafana` | Off | Offer a browser link to a specific Grafana dashboard for this Nomarch instance. Only available in live mode. |
| `-demo` | Off | Generate one hour of sample data and continue updating it. This mode ignores `NOMARCH_URL` and rejects live source or file flags. |

Only `-demo` offers [**Demo examples**](use-cases.md#compare-two-rollouts).
Opening it loads the questions and matches them to retained reports.
If the page has no reports yet, the picker requests them on demand.
Closing it leaves the current search and time range intact. If the
dashboard reconnects to a live source, it closes the demo dialogs.

The server requires a source or explicit demo mode. It retains samples
in memory and does not persist snapshots. Restarting the UI clears its
metrics history. An enabled report reader can pick up older lines from
the configured file on restart.

Supply the same configuration that Nomarch loaded. The UI checks field
names, required flags, child references and limits before it starts.
It warns if the names in the file and in the metrics differ, or if an
observed count exceeds a configured cap. Matching names alone cannot
confirm service order. Keep the files in sync across deployments.

## Check what Nomarch logs

Open **Pipelines**, select a name and read **Log output**. The settings
answer two different questions.

| Row | What On enables | What Off keeps |
| --- | --- | --- |
| Completions | One success report per completed ID, available to UUID lookup when captured. | Completion counts and individual loss reports. |
| Batch metadata | A line with the request's tags and its list of UUIDs when the sender supplies metadata. | The check-ins. Nomarch still validates the incoming metadata. |

**Server** shows the last successful scrape for that pipeline. With
`-config`, **File** shows what the UI read at startup. Both file settings
default to On. The demo only shows its generated configuration. On a
disconnected dashboard, **Last sample** can predate a restart.

- If **Server** says **On** and **File** says **Off**, check the address
  in **Connection** and the configuration paths used to start both
  processes. A change on disk takes effect when each process reloads
  its configuration at startup. Check the next successful sample.
- **Unknown** means the server omitted that setting. Older servers
  can ignore `log_metadata: false` and still write every tag and UUID.
  Omit sensitive data at the sender. Check each instance before relying
  on a change.
- If **Completions** is **Off**, a successful event can be absent from
  [UUID lookup](#look-up-a-uuid). A metadata line says that Nomarch
  admitted a batch. It cannot prove that an event completed.

These settings control what Nomarch tries to write. They cannot verify
that a log collector stored a given line. Individual loss reports still
contain event IDs, even with both settings off.

## Reading a time range

The 5m, 15m and 1h views end at the last successful sample. The collector
takes differences of adjacent cumulative counters. A failed scrape,
process restart, decreasing counter, long delay or incompatible histogram
breaks the series. The aggregate skips an interval if a selected pipeline
cannot provide a valid delta. Individual pipeline rows can have more
coverage. See [the counter reset diagram](intervals.md#why-checking-the-middle-matters)
for a case with 15 seconds of combined data and 20 seconds on one
pipeline.

The header shows the observed duration. Each interval counts
when its ending sample falls inside the range, excluding the left edge.
The first interval can begin just before that edge. With a seven-second
poll, a five-minute chart can therefore include 301 observed seconds.
The browser filters reports by their own timestamps. A live report near
the boundary can appear in a different interval from its counter change.

**Since Nomarch started** uses the latest cumulative counters, including
activity before the UI connected. These totals change with the pipeline
filter and survive a UI restart. A Nomarch restart resets them. The
time selector only changes the range statistics and the chart. For
example, a quiet five-minute window can show zero check-ins even when
Nomarch has processed thousands of IDs since startup. Find the totals on
**Connection** for all pipelines or beside **Throughput** when running
without a report file.

| Field | Interpretation |
| --- | --- |
| Check-ins/s | New IDs plus updates, divided by observed seconds. Updates include retries. |
| Completed | IDs reaching every required service during valid intervals. Some may have started before the selected range. |
| Tracked IDs | Current live records, including completed IDs awaiting expiry. |
| Incomplete | Reportable incomplete expiries. Startup suppression has its own counter. |
| Queue | Batches waiting at the most recent scrape. A brief spike between scrapes might never appear here. |
| Batches/s | Processed batches divided by observed seconds. A rejected batch contributes zero. |
| Mean size | New IDs plus updates divided by the number of processed batches. Each check-in counts, including retries. |
| Batch p95 | Estimate in the 95th percentile bucket of the combined processing histogram. It excludes queue wait and expiry work. A `>` marks a lower bound in the open-ended bucket. |
| CPU | Change in process CPU seconds divided by elapsed seconds over the latest valid interval, in cores. |
| Memory | Latest process resident set size in MiB. Process metrics can be absent. |

The check-in and completion cards switch to minutes or hours at low
rates. One check-in in 15 minutes displays as `4/h`. The pipeline table
and throughput chart use seconds. In the table, `<0.01` distinguishes rare
activity from a measured zero.

A dash means there isn't enough information. A zero means the measurement
was available. Avoid computing a failure percentage by dividing incompletes
by new IDs from a short range. Those groups may come from different windows.

### Compare CPU and memory

Open **Connection** and pick **5m**, **15m** or **1h**. The **Nomarch
process** card shows the last CPU interval and latest resident memory
reading. The charts below it cover all pipelines on that process.
Hover over a bar or focus its chart and use the arrow keys to inspect
a time. Home and End jump to the first and last bars.

![At 21:33 the CPU chart shows six observed intervals covering 30 seconds at 293.724 mCPU. The memory chart shows its own sampled highs.](process.png)

In this demo, 293.724 mCPU means the server used about 0.294 cores
on average. For a Kubernetes rollout, compare that value with the
container's CPU limit and check [Grafana](#open-the-same-range-in-grafana)
for the same interval and instance. Other pipelines share this CPU.
A jump during a rollout alone cannot identify the worker that caused it.

- **CPU usage** divides the change in process CPU seconds by the valid
  elapsed time, then multiplies by 1,000. A two-second interval using
  one core and eight idle seconds give 200 mCPU over ten seconds.
  Irregular scrapes keep their actual duration.
- **Resident memory** shows the largest sample in each bar, in MiB.
  A short spike between scrapes can be missed. If memory stays high
  after a burst, [compare tracked IDs with the end of the window](../../docs/capacity.md).
- A thin baseline marks a measured zero. Dashed outlines indicate
  missing or partial observations. A restart, missed scrape, lengthy
  pause or CPU counter reset breaks the CPU interval. A memory sample
  can still be available at the end of it. A reset confined to one
  pipeline can interrupt the aggregate event counts while process
  readings continue.

With the default five-second poll, bars span 10 seconds, 30 seconds or
two minutes respectively. Each CPU interval belongs to the bar containing
its final sample. The UI keeps the earlier reading needed to compute the
first valid interval, even when it precedes the one-hour cutoff. Memory
uses only readings inside the selected range. [Refresh measurements](performance.md#the-connection-page)
show the cost of returning both series.

### Compare totals

Suppose Grafana shows an ID-limit refusal while the UI shows zero.
In **Pipelines → Event counts**, choose **Compare totals**. Pick a
pipeline first to narrow both columns. For the whole server you can
also open **Connection → Since Nomarch started → Compare totals**.

On a test server, we finished four attempts on each of three pipelines
and tried a fifth [Kubernetes rollout](walkthrough.md#compare-three-tracking-windows).
The server refused that batch. We connected the dashboard, waited for
its first sample, then finished two more tenant signups.

<img src="compare-totals.png" width="490" alt="Two seconds of observed activity contain 8 check-ins, 2 completions and zero ID-limit refusals. The process has 49 check-ins, 14 completions and 1 refusal since startup.">

The five-minute range contained just **two observed seconds**. The
UI saw eight new check-ins in that time. The server had already seen
41, so the right column shows 49. The refusal happened before the
first sample. Filtering to `k8s-rollout` showed zero recent check-ins
and thirteen since start, including a retry that used an existing ID.

- **Last 5m**, **Last 15m** or **Last 1h** sums valid intervals in
  that range. A dash means no usable pair of samples was available.
- **Since start** reads the latest cumulative counters. Compare this
  column to the corresponding raw counters for the same instance in
  [Grafana](#open-the-same-range-in-grafana). A rate or an increase
  over a moving range answers a different question.
- A range can span a restart. It can include completed work from the
  previous process even though the latest counters restarted at zero.
  [Check the skipped interval](#explain-a-gap) before subtracting
  columns or drawing a conclusion about missing work.

Both columns come from the same dashboard response. The comparison
stays fixed while you read it. Close it to resume automatic updates.

### Explain a gap

If the header says **Skipped 3 intervals**, choose **See why**. The
dialog lists the six most recent intervals excluded from the selected
range, newest first. Each shows the two sample times and their elapsed
time. The count above the chart includes every gap in the range.

![Example of a decreasing counter, interrupted collection and a process restart in the skipped intervals dialog](gaps.png)

The screenshot uses generated readings with three simulated gaps.
In the first row, two pipelines have invalid changes. Select the
pipeline name to check its own history. A healthy pipeline may still
show activity for those seconds even when the combined chart has a
break. If Grafana is configured, **Open in Grafana** opens a full
time range around the end of that interval.

| Observation | What to check |
| --- | --- |
| Process start time changed | Compare the rollout, process start time and target address. A new process starts its own counters. |
| Collection was interrupted | A poll failed or its time went backward. Check **Connection** for the current source status. |
| Samples arrived late | Two valid readings are more than twice the polling interval apart. Check sleep, suspension and scheduling delays. |
| Pipeline missing from a sample | Confirm the name and instance on both sides of a configuration change. |
| Histogram boundaries changed | Verify that the processing histogram uses the same bucket limits across builds. |
| Inconsistent histogram counts | Inspect resets and bucket deltas. Each cumulative bucket must include the changes in the smaller buckets. |
| Counter decreased | Check for a restart or a load balancer switching the collector to a different instance. |

An interval gets one explanation. A changed process start time takes
priority over an interrupted poll, which takes priority over a long
delay. Otherwise the dialog names the first affected pipeline in sorted
order and counts the affected pipelines in the selection. Changing
filters recalculates both the gaps and the totals.

While a poll is failing, the UI shows the last good reading and a warning.
The gap appears after collection resumes and provides its second timestamp.
Separate loss reports can still show events during the skipped interval.

### Compare batch sizes

Open **Pipelines**, choose **All pipelines**, then select **Batches**.
The smallest mean sizes appear first. Select **Batches/s** to find
senders making the most frequent requests. Check the queue and batch
p95 alongside those rates. A sender carrying three check-ins per request
once an hour has very different costs from one doing so 500 times a second.

The mean reflects processed requests. It cannot tell you the sender's
configured size limit or how long a check-in spent waiting for a flush.
A low mean can come from a timer firing before a batch fills. Check that
timer and the sender's arrival rate before raising the limit. The
[Nomarch batching guide](../../docs/batching.md)
compares server CPU with the time a check-in waits for an acknowledgement.

**Batch processing** combines the selected pipelines by dividing total
check-ins by total batches. If one processed 16 check-ins in a single
batch and another processed 12 in four batches, the combined mean is
28 ÷ 5 = 5.6. The aggregate uses only intervals valid across the selection.
While idle, the rate reads zero and the mean shows a dash. To see past
work, look at **Since Nomarch started**.

On a phone, use **Sort by** and the direction button. Each table keeps
its own sort order while the page is open. Bookmark `#pipelines?table=batches`
to return to this view. The [webhook walkthrough](walkthrough.md#check-the-size-of-a-batch)
gives you exact counts to check against a running server.

### Count batches over a processing time

How many webhook batches took longer than 1 ms to process? Open the
[webhook demo](http://127.0.0.1:18082/#pipelines?pipeline=webhook-delivery&table=batches).
Under **Batch processing**, select **Time breakdown**. Choose **1 ms**
in **Batches over**. The count and share change immediately as you try
other thresholds. The sample stays fixed until you close the dialog.

<img src="timings.png" width="560" alt="Webhook demo with 34,785 of 139,138 batches over 1 ms. A line separates the slower bands below it from those at or below the threshold.">

In this 15-minute demo snapshot, about one in four batches took more
than 1 ms. Choose **5 ms** and the count falls to 4,174, about 3%.
Both answers come from measured bucket counts. By contrast, **p95**
estimates where the 95th percentile falls inside a bucket. The demo
cannot tell you exactly how many batches exceeded 3 ms because it
groups everything over 1 ms through 5 ms together.

- Each row counts a batch once. A batch taking exactly 1 ms belongs
  above the dividing line when **1 ms** is selected. The final row
  includes everything slower than the largest measured threshold.
- The timer covers Nomarch's batch processing. Check queue depth and
  sender timings separately if the HTTP request or webhook was slow.
- Check **observed** time and [gaps](#explain-a-gap) before comparing
  pipelines. The count, share and p95 all use the same valid intervals.
  A quiet interval can have zero batches. Without a valid pair of
  readings, the UI waits for data.

### See when batches shrink

Choose **Size history** in **Batch processing**, or switch the chart on
**Overview** to **Batch size**. Each bar is the mean for one interval.
The legend gives the mean for the whole range. Hover, tap or use the arrow
keys for the check-in count, processed batches and sample coverage.
An interval with no processed batches has no mean. A dashed column
marks a gap in the samples.

Try the [webhook demo](http://127.0.0.1:18082/#overview?pipeline=webhook-delivery&chart=batches).
The simulated workers normally send up to 64 check-ins per request.
For two minutes in each eight-minute cycle, their limit drops to eight.
The same flow of alerts takes more requests. Compare the valleys with
**Throughput** to see why a steady check-in rate can hide a change in
request volume. A bar spanning a transition mixes both batch sizes. The
demo keeps observations from different services in separate requests.

![The webhook chart has two dips from about 64 to eight check-ins per batch. A selected interval shows the counts behind its mean.](batch-size.png)

### Find when a problem started

Open the **Throughput** menu on **Overview** or in a selected pipeline.
Use the chart to distinguish a missed deadline from trouble sending
check-ins.

| Chart | Unit | What to check |
| --- | --- | --- |
| Throughput | Check-ins and completed IDs per second | Did all traffic stop, or just completions? |
| Incomplete IDs | Reported expiries per bar | Select a bar and compare the UUIDs logged in those seconds with worker logs. |
| Intake issues | Refused or unconfirmed batches per bar | Select a bar to see affected pipelines and rejection reasons. Check client responses before retrying. |
| Batch size | Check-ins per processed batch | Did the sender change its flush timer, size limit or grouping by destination? |

![The 15-minute view shows 40 incomplete IDs grouped into 30-second bars. The table lists losses by pipeline.](incomplete.png)

By default the **5m**, **15m** and **1h** views use 10-second,
30-second and two-minute bars. With a slower collector, the bars cover
at least one polling interval. Counts follow the end time of each
sample. A scrape at exactly 10:30:00 belongs to the bar ending then.
The range can cut through the first and last bars.

Hover or use the arrow keys to inspect a bar's times, count and sample
coverage. A dashed column marks a gap. **Partial data** means the bar
contains both valid and skipped intervals. Only valid intervals
contribute to the total.

One refused batch can contain many UUIDs. If no check-in for an attempt
reaches Nomarch, that attempt cannot expire. Compare **Intake issues**
with **Incomplete IDs** and check the client before concluding that a
worker failed.
Try the [live rejection example](walkthrough.md#trigger-a-real-capacity-rejection).

### Explain a refused batch

Open [Intake issues in the demo](http://127.0.0.1:18082/#overview?chart=intake).
A short burst can fill the queue between scrapes. The latest **Queued**
value can already be zero by the time you look.

1. Pick a bar with four batches. You can also focus the chart, use
   the arrow keys and press Enter. **Latest issue** jumps to the
   newest bar with a refusal or an unconfirmed batch. It skips empty
   bars and gaps. A bar with both valid and skipped samples shows
   **Partial data**. The demo periodically simulates
   three refused webhook batches and one refused catalog batch in
   the same interval.
2. Select `webhook-delivery` in the dialog. **Pipelines** shows its
   counters for the full selected range. Check **Batch processing**
   and compare the latest queue depth with the accumulated refusals.
3. Back on **Overview**, choose **Check intake** in the table to
   open the affected pipeline's chart. If the window is full and the
   UI observed an intake issue, **At limit →** opens the same chart.
   A link to that view includes
   `chart=intake`. The [incomplete chart](http://127.0.0.1:18082/#overview?chart=incomplete)
   uses `chart=incomplete`.

<img src="intake.png" width="490" alt="Four batches hit full queues in 30 seconds. Three belong to webhook delivery and one to catalog changes.">

| Reason | What to do next |
| --- | --- |
| Queue full | Check worker bursts, processor latency and slow report writes. Follow the client's retry budget and backoff policy. |
| ID limit reached | Check new UUIDs per batch, live IDs and the window. Completed IDs still occupy slots. See a [sender retry after HTTP 503](../../docs/outbox.md#c-and-d-hit-the-id-limit). |
| Unavailable or unconfirmed | The processor may have been unavailable or its admission reply may have been lost. Check the original attempt before replaying work. |

A bar counts **requests**. It cannot tell you the UUIDs or number of
events in a rejected batch. The breakdown uses the same valid samples
as the chart. **Partial data** means at least one interval was skipped.
The collector needs only metrics for this view. If Grafana is configured,
the dialog links to the surrounding range and selects the affected
pipeline when there is just one.

### Open the reports behind a spike

The tallest bar above covers 16:16:30 to 16:17:00. Did one service miss
five check-ins, or did several applications miss their deadlines?

1. With `-reports` enabled or in demo mode, select a nonzero bar on
   **Incomplete IDs**. You can also focus the chart, use the arrow keys
   to choose a bar and press Enter.
2. **Loss reports** pins the interval. The table below shows five
   attempts in five pipelines. The GitHub Actions run is missing both
   jobs. The rollout is missing only `route-verified`.
3. Choose a pipeline, service, combination or search term to narrow
   the list. The interval stays fixed across pipeline changes and
   refreshes. Choose **Show full 15m** or a range button to return to
   rolling time.

![The five reports logged during the selected 30 seconds span a release, GitHub Actions, catalog search, Kubernetes and a SaaS export.](interval.png)

The clock uses your browser's time zone. The table includes log entries
**after** the left edge and **through** the right edge. A report at
16:16:30 belongs to the previous interval. A report at 16:17:00 belongs
to this one. The bar assigns counter changes by scrape time, so these
counts can differ. Check nearby times and [retention](#report-retention)
if you see fewer reports than expected. Pinning an interval doesn't
preserve its rows when they rotate out.

The URL fragment stores `after` and `through` as milliseconds. The browser
applies the filter locally. A zero, a gap without samples or a disabled
report reader leaves the chart available for inspection only.

## Compare ID capacity

Open **Pipelines → All pipelines → Capacity**, or bookmark
`#pipelines?table=capacity`. The fullest windows appear first.
The table uses the latest successful sample for slot counts and queue
depth. **ID refusals** counts batches rejected at the ID limit during
the selected range. A dash in this column means the UI has no usable
interval. A single refusal can affect a whole batch.

![The rollout has four tracked IDs, zero free slots and one refusal. Onboarding has 33 slots free. GitHub checks have no count limit.](occupancy.png)

In the [three-pipeline exercise](walkthrough.md#compare-three-tracking-windows),
each pipeline completed four attempts. Only the rollout filled its
window. A zero queue cannot tell you whether a new ID will fit. Even
after the first slot opens, the earlier refusal stays visible until
it ages out of the selected range.

Select the **1 →** under **ID refusals** to open the rollout's
[**Intake issues** chart](#explain-a-refused-batch) for the same time
range. The link focuses the most recent bar that includes **ID limit
reached**. Press Enter or select that bar for the breakdown. **Latest
issue** instead opens the newest affected interval across all reasons.
A newer queue refusal may be in a different bar. Use the browser's
Back button to return to **Capacity** with the same sort order.

![The intake chart highlights the rollout's earlier refusal even after the most recent samples have returned to zero.](latest-intake.png)

| Column | How to use it |
| --- | --- |
| **Occupied** | Compare the share of each cap in use. Only a full window reads 100%. A dash means there is no reliable percentage. |
| **Tracked IDs** | Count distinct live IDs, including completed attempts waiting for expiry. |
| **ID limit** | **Uncapped** means time alone controls expiry. **Unknown** means the UI has no limit information. Check the [source label](#where-the-limit-comes-from). |
| **Free slots** | Sort ascending to check which pipeline has the least room for a burst. A newer batch may already have used these slots. |
| **Window** | Compare the time each ID occupies a slot with the expected length of a run. |
| **Queued** | Check how many batches are waiting for the processor. A capped pipeline decides whether they fit after dequeueing. A full queue has its own [refusal counter](#explain-a-refused-batch). |

Select the pipeline name to [estimate demand](#size-a-tracking-window)
and compare the file with the server. If an old configuration shows
fewer slots than the server already tracks, the table leaves the
percentage and free count as dashes. Verify the file and the target
before using them to size the pipeline.

## Size a tracking window

Open **Pipelines**, choose a pipeline and look at **ID capacity**.
The top of the card shows the latest number of live IDs. When the
configuration sets a limit, the bar shows how many slots they occupy
and the text shows how many distinct new IDs would fit at that sample.
The service can still accept updates to tracked IDs at the limit.

The calculator below the bar answers a different question. How many
slots would a steady stream of **new** IDs need for a given window?
Multiply new attempts per second by the window in seconds, then round
up. Updates and retries use existing slots. Completed IDs also keep
their slots until expiry.

For example, [open tenant onboarding in demo mode](http://127.0.0.1:18082/#pipelines?pipeline=tenant-onboarding).
Its synthetic traffic has an 80,000-ID limit. The server's smaller
example configuration uses a different cap.

| New IDs per second | Window | Estimated slots | Compared with 80,000 |
| ---: | ---: | ---: | ---: |
| 200 | 300 s | 60,000 | 20,000 free |
| 200 | 400 s | 80,000 | At the limit |
| 300 | 300 s | 90,000 | 10,000 over |

![The onboarding demo shows live usage above a separate estimate for 300 signups per second over five minutes.](capacity.png)

**Reset** uses the selected range's recent average new-ID rate and
the configured window. If there is no measured traffic, enter a rate
yourself. Edits stay in this tab across refreshes and clear when you
leave the pipeline. They never change the running server.

Allow extra room for bursts and for the time between expiry checks.
The measured average excludes attempts Nomarch rejected. Check client
traffic and **ID limit reached** before sizing an overloaded pipeline.
A shorter window can save space but report slow workers prematurely.

### Where the limit comes from

**Server** means Nomarch reported the values in its last successful
scrape. The bar, pipeline status and **Reset** all use those values.
With a reported limit of zero, **No ID limit** means IDs expire by
time alone. A failed scrape or a paused tab shows **Last sample**.
The demo uses its own generated limits.

**File** means the UI read the value from `-config` at startup.
An older server may report neither setting. The panel labels each
source separately if only one value comes from the server.

Suppose the file allows 18 IDs for two minutes. The running process
reports three slots and a 60-second window. After three IDs complete,
the meter reads **3 tracked** and **0 slots free**. A fourth distinct ID
can receive a 503 even though all three jobs finished. Check the source
address and the file paths used by both processes before changing capacity.

| What the panel shows | What to do |
| --- | --- |
| **At limit** | Check ID-limit rejections. Retries for known IDs still fit. |
| **Limit unknown** | Enter a rate and window to estimate demand. The UI cannot calculate free slots. |
| **Window unknown** | Enter a duration. A blank duration never becomes a zero-second window. |
| **Check the configuration** | The count exceeds the available limit or the browser cannot represent the inputs exactly. Verify them at the source before sizing. |

If the server reports neither value and the UI has no matching file,
the capacity card stays hidden. Service names and dependencies always
require a matching file in live mode.

## Investigate a loss

1. Compare the **Incomplete** counter with startup suppression, queue-full,
   capacity and unavailable responses. A missed check-in can be a reporting
   failure, a worker failure or a late result.
2. Select a pipeline under **Pipelines**. With reports and a matching
   configuration, each service with losses links to its reports.
   **Loss reports** opens with the four most frequently missed services.
   Select a card to filter the table by service and pipeline. Choose
   **Show 4 more** (or the remaining number) to see lower counts.
3. Select an event UUID to see the missing services and observed bits.
   Open **Service map** to follow that attempt. Bit 0 is the rightmost
   position in the mask and the first service in `config.json`.
4. Check the named worker's logs and the reporting client's HTTP response.
   Confirm the UUID belongs to the same attempt before replaying any work.

### Interpret the counts

In **Loss reports**, use **Services** to count how often a worker was
missing. A single report can count against several workers. Switch to
**Combinations** to give each report exactly one place in the ranking.
For example, select `stored + downloadable` to find exports missing both
check-ins. Select `downloadable` alone in this view to find exports
where every other required check-in arrived.

Each card belongs to one pipeline. The bars show the fraction of retained
reports in the selected range, before you filter or search. An active
filter appears above the table even if its card falls below the top four.
Switching views clears the card selection and keeps the search term.
**Clear filter** also leaves the search term in place.

Use the **Incomplete** counter to measure volume. A busy pipeline can
push older reports out of the list before the selected time range ends.

### Read the service map

From **Pipelines**, the map shows the names, bit positions and required
flags in the configuration. From **Loss reports**, it also shows which
services checked in for the selected UUID by expiry.

| Status | What it means |
| --- | --- |
| Seen | This service's bit was set. |
| Missing | A required service had no check-in. |
| Unseen | An optional service had no check-in. |

Arrows follow the configured `children` links. Check-ins may arrive in
any order. A missing parent and a seen child are both possible. Select
a service to see its immediate parents and children. Use the menu by
the pipeline name to jump to any service. **Full map** is available when a small set of
groups can show every link exactly. For cycles, uneven branches or
larger configurations, follow direct links one service at a time.

If the reported names or set bits contradict the configuration, the UI
hides the map for that event. Even a matching mask can hide an old
service order. Check which config the server used at expiry.

### Look up a UUID

Use this when you have a UUID from a CI job, an application log or a
support request. Enable the lookup only when local users may read
completion details. The listener has no login.

```sh
./nomarch-ui -nomarch http://127.0.0.1:8080 \
  -reports /path/to/nomarch.log -lookup
```

On **Loss reports**, choose **Look up UUID** and enter a full UUID.
You can also open a loss report and choose **Look up this UUID**.
Results can include completions, even for attempts with no loss.
The ordinary search box only filters retained losses.

The lookup reads the latest 2 MiB of the current **primary file** on
demand. It ignores the dashboard's pipeline and time filters and never
searches the comparison file. It returns up to 32 recent matches in
file order. That order describes when Nomarch wrote each report.
Different stage deadlines can change the order of loss reports.
If a pipeline appears twice, check for a reused UUID or duplicate log
lines before drawing a conclusion.

**No matching reports** can mean the UUID never reached Nomarch,
[completion logging](#check-what-nomarch-logs) was disabled, or the relevant lines have rotated
out. The reader skips unfinished lines, lines over 32 KiB and a
possible line fragment at the start of a clipped file. It displays
**Limited history** when it detects a cut or a skipped candidate.
If a rotation is in progress, retry after the next collection interval.

The demo provides generated examples linked to retained losses. To
check a successful attempt against real server output, try the
[release walkthrough](walkthrough.md#follow-four-release-attempts).

### Compare loss reports

When workers use a load balancer, one Nomarch process can miss a
check-in that another process received. Collect plain stdout from
each instance in a separate local file. Connect the UI to the one
whose counters you want to investigate.

```sh
./nomarch-ui -nomarch http://127.0.0.1:8080 \
  -config /path/to/primary/config.json \
  -reports /path/to/primary/nomarch.log \
  -compare-reports /path/to/second/nomarch.log
```

In **Loss reports**, select **Both logs** to show primary rows whose
exact pipeline name and UUID also appear in the second file. The two
buttons count primary rows in the selected range and pipeline before
service filters and search. A pinned interval also uses primary times.
The comparison checks the second reader's entire retained list, since
each tracker starts its own deadline.

| What you see | What to check |
| --- | --- |
| One report on each side | Open the UUID. Compare both timestamps, masks and missing lists. If the missing bit is present on the other instance, check how the workers chose their destinations. |
| Repeated UUID | Only the counts are shown for the match. Use the original logs to separate attempts. The UI can't reliably pair them. |
| No match | Check both readers on **Connection**, then check the client and worker logs. A completed attempt on the second instance has no loss report. |
| Comparison unavailable | Return to **All** for primary reports. Check file permissions and confirm that both paths resolve to distinct regular files. |

Each reader has its own [retention limits](#report-retention). If a
rotated file moves between the two readers, the UI excludes repeated
keys from that same file and indicates limited history. It cannot
distinguish copied lines in separate files from independent observations.

The service map, counters, search terms and Grafana link refer to
the primary instance. The UI does not scrape the second server or
combine masks into a completion. Try the
[two-instance example](walkthrough.md#compare-two-nomarch-instances)
to see the difference between a split signup and a missing role.

### Report retention

The reader inspects up to 2 MiB of new data from a file at each poll.
It skips lines over 32 KiB and keeps at most 500 matching reports across
all pipelines, newest first. It understands the named loss format from the
[optimized server](../../README.md).
The retained list excludes metadata, success lines and arbitrary log
text. [UUID lookup](#look-up-a-uuid) reads completion lines separately
when enabled. Restrict access to the original file, which can contain
more detail than the UI.

The reader follows renames and checks the tail of the previous read to
detect truncation. Fast rotations, writes to an old descriptor after a
rotation, or a large burst can lose entries. The UI indicates limited
history when it detects skipped bytes, malformed loss lines or retention
limits. Report timestamps come from the server. Clock skew and collector
start time can make visible report counts differ from counter deltas.
Keep the original logs if you need a complete history. The
[reader benchmarks](report-reader.md) show what the UI processes when
10,000 IDs expire together.

While **Loss reports** is open, the tab keeps the last list in memory
and reapplies the selected time range on every refresh. A report can
therefore leave the table without a change in the file. With a single
log the tab can [fetch just the new rows](report-refresh.md). A new
match in a second log can change an older report, so the tab requests
the complete comparison when it changes.

## Open the same range in Grafana

Use this when you want to compare a missing job with longer-term queue
pressure or process load. First [import the Nomarch dashboard](../../docs/grafana.md).
Select the job and instance that correspond to the server you are
investigating. Pass its dashboard URL to the UI. For example, when
monitoring the loopback simulator with the default Grafana port, run

```sh
./nomarch-ui -nomarch http://127.0.0.1:18081 \
  -grafana 'http://127.0.0.1:3000/d/nomarch-pipelines/nomarch-pipeline-monitor?var-job=nomarch&var-instance=127.0.0.1%3A18081'
```

1. Choose a pipeline and range. To hold a particular view, pause updates.
2. Select **Grafana** by the title. The browser opens a new tab for the
   same interval ending at the last good sample. If you start from a
   loss report, **Open in Grafana** selects that report's pipeline.
3. Check the job, instance and time range in Grafana. Compare trends
   with the latest UI samples. A Prometheus scrape can land at a
   different time from the UI poll. Rate queries also smooth values over
   their own lookback intervals.

For a pinned interval, the link includes the surrounding 5, 15 or 60
minutes. A ten-second bar can be shorter than one Prometheus scrape.
The link leaves room for later scrapes when available and stops at the
last good sample at the latest.

Use an HTTP or HTTPS dashboard URL containing `/d/<uid>`. A subpath such
as `/grafana/d/<uid>` works too. The link keeps `orgId`, `var-job` and
`var-instance` when supplied. It replaces the pipeline and time settings
with [Grafana URL parameters](https://grafana.com/docs/grafana/latest/visualizations/dashboards/build-dashboards/create-dashboard-url-variables/)
and drops other query fields. The dashboard must support `var-pipeline`
and the **All** selection.

The browser visits Grafana only when you follow the link. The collector
has no Grafana credentials. Use the browser's normal login. Keep secrets
out of the dashboard URL, which is visible to anyone who can read UI
state. The link includes the pipeline name and time bounds. It omits
event UUIDs, search terms, report contents and local file paths.

## Local endpoints

| Request | Response |
| --- | --- |
| `GET /healthz` | UI liveness. The server can be healthy while Nomarch is unreachable. |
| `GET /api/state?range=15m&pipeline=tenant-onboarding` | Current snapshot, pipeline rows, range deltas in `summary`, cumulative counts in `lifetime` and chart points. Omit `pipeline` for aggregate data. |
| `GET /api/state?range=1h&view=summary` | Same counters, rates, histogram estimates, gap counts and log status. Returns an empty `points` array and omits `batchBars`, `intake` and `barPeriod`. |
| `GET /api/state?range=15m&view=summary&timings=1` | Adds [batch processing counts](#count-batches-over-a-processing-time) for the selected pipelines. Works with full and summary views. |
| `GET /api/state?range=1h&view=process` | The all-pipeline summary plus `processBars` and `barPeriod` when readings exist. A pipeline name returns HTTP 400. |
| `GET /api/reports` | The retained report list, or an empty array when disabled. A client with a previous list can [request changes](report-refresh.md#reading-updates-from-the-api) with `Nomarch-Report-After`. |
| `GET /api/lookup` | Available when `log.lookup` is true. Supply one UUID in the `X-Nomarch-Event` request header. The response contains `rows` and a `limited` flag. |

Times in the JSON API use Unix milliseconds except for `started`, which
is the process start time in Unix seconds. Durations in `seconds` and
`p95` use seconds. `range` and `interval` use milliseconds. A source error
appears in `problem` while `at` remains the last good observation and
`attempt` advances. The optional `grafana` link appears only after a
successful live sample when `-grafana` is configured.

Omit `view` or request `view=full` to include pipeline charts. Overview
and selected pipeline details use this response. Loss reports and the
Pipelines list use the [smaller summary response](performance.md).
Connection requests `view=process`. All three views read the same
history and keep the collector on the same schedule.

Pipelines adds `timings=1` to its request. Each `timings.atMost[i]`
counts batches that took at most `timings.upperSeconds[i]` seconds.
Subtract it from `summary.batches` to count slower batches. For example,
if 6 of 10 took at most 1 ms and 8 took at most 5 ms, two took over 1 ms
through 5 ms and two took over 5 ms. Bounds come from the connected
server. With no usable intervals the response omits `timings`. During
an observed idle interval it returns zero counts.

Each pipeline row can include `completionLogging` and `metadataLogging`.
The UI reads these optional booleans from `nomarch_completion_logging_enabled`
and `nomarch_metadata_logging_enabled`. Zero means off, one means on.
An absent gauge leaves that key out of every response. The UI never
substitutes the optional `definition.log_completions` or
`definition.log_metadata` fields from the file for a missing measurement.

Two more optional fields come from the server. `trackingLimit` is
`nomarch_tracking_limit_events` and `trackingWindow` is
`nomarch_tracking_window_seconds`. A zero limit means uncapped. Each key
is omitted independently if its gauge is absent. Values larger than
JavaScript's largest safe integer can be rounded on the wire. The
[capacity calculator](#where-the-limit-comes-from) skips arithmetic
outside that range.

All views include `gaps`. When it is positive, `recentGaps` holds
up to six [skipped intervals](#explain-a-gap) in descending time order.
Each has `from` and `to` in Unix milliseconds and a `reason`. The reason
is `restart`, `scrape` or `delay` for the whole source. A pipeline issue
uses `missing`, `buckets`, `histogram` or `counter` and adds the first
`pipeline` plus the `affected` count.

The optional `barPeriod` in `/api/state` is in milliseconds. The bar
arrays use `through` for the inclusive end of each bar. The last bar
is clipped at the last successful sample. Empty arrays are omitted.

- `processBars` contains up to 31 rows. For CPU, divide `cpuSeconds`
  by `seconds` when `cpuIntervals` is positive to get mean cores.
  For memory, `rss` is the largest reading in bytes when `rssSamples`
  is positive. Compare each count with `samples` to detect missing
  values. The optional `gap` flags an interrupted series.
- `batchBars` contains up to 31 rows with the selected pipelines' total
  `checkins` and `batches` in each active interval. Divide the totals
  only when `batches` is positive. Check `points` for sample gaps.
- `intake` contains one row per affected `pipeline` and bar, with
  `queueFull`, `limitRejected` and `unavailable` counts.

With `-compare-reports`, `/api/state` includes the second reader's
`comparison` status. A primary row in `/api/reports` can have a `match`
with `primary` and `other` occurrence counts. Only a one-to-one match
includes the second report's `at`, `mask` and `missing`. The response
omits both file paths and UUIDs found only in the second log.

The lookup endpoint accepts no query parameters. The UUID travels in
a header to the local UI and stays out of URLs and Grafana links.
Each row includes the event `id`, `at`, `pipeline`, `mask`, `completed`
and `missing`. A completion has `missing: null`. The endpoint admits
one lookup at a time. A concurrent request gets HTTP 429, an invalid
UUID gets HTTP 400 and an unavailable file gets HTTP 503.

If the dashboard stays empty, check `GET /` for `service_id` set to
`nomarch` and `status` set to `pass`, then verify `GET /metrics` exposes
the per-pipeline counters, gauges and histogram. The
[server operations guide](../../docs/operations.md)
lists the available metrics. Use **Connection** to check the latest
attempt and report reader status.
