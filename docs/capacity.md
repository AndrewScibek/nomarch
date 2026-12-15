# Size Nomarch for bursts

[Docs](README.md) · [Example workloads](use-cases.md) · [Grafana dashboard](grafana.md) · [Trial data](benchmarks/glibc/README.md)

A SaaS launch can fill the ID window while every worker is healthy.
A CI runner can leave a process with high resident memory long after
all its builds finish. Check **how many IDs are live** and **how much
memory the process uses** separately.

## Start with the busiest window

Use the largest number of distinct attempts that can start within one
deadline. Count a retry of the same UUID once while it is live. Count
a second build of the same commit separately if it has a new UUID.
Completed attempts stay in memory until their original deadline.

| Example | What arrives in one window | Slots in use |
| --- | --- | ---: |
| [SaaS onboarding](use-cases.md#tenant-onboarding) | 20 new signups per second for 5 minutes | 6,000 |
| The same launch | The normal 6,000 plus a one-time import of 5,000 | 11,000 |
| [GitHub Actions](use-cases.md#github-checks) | 600 runs in 20 minutes, each with a start and two passing jobs | 600 |
| [Kubernetes rollout](use-cases.md#k8s-rollout) | 40 distinct deployments in 10 minutes, even if probes retry | 40 |

The [example configuration](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/use-cases/config.json) allows
10,000 IDs per pipeline. If 6,000 signups are still live, a single
batch of 5,000 new UUIDs will get HTTP 503. Nomarch admits **none**
of that batch. Retrying it immediately or splitting it into smaller
requests cannot create the 1,000 missing slots. Either spread the
import across expiries or leave enough capacity for it in advance.
An update containing only existing IDs can still fit.

Leave room for variation in traffic and delays in expiry processing.
Shortening a window frees slots sooner but can flag slow workers.
Check the end-to-end time for the slowest required branch, including
queue waits and retries, before changing the deadline.

## Confirm the running settings

Check `nomarch_tracking_window_seconds` and
`nomarch_tracking_limit_events` for each instance and pipeline. A
positive limit counts distinct IDs. A zero limit means the window
alone determines retention. A missing series leaves the setting unknown,
as on earlier releases. These settings are available at startup. The
separate `nomarch_tracked_events` gauge updates about once a second.

For example, three completed runs can occupy all three slots for a full
minute. The success counter has already risen by three. The first slot
opens when the first ID expires. A fourth run that arrives before then
can still receive an [ID-limit rejection](operations.md#responses).
[Watch a full rollout window in Grafana](grafana.md#why-can-an-empty-queue-reject-a-rollout)
and verify when the next ID fits.

To show the percentage occupied on capped pipelines, filter out zero
limits **before** dividing. Prometheus pairs the values by the target
and pipeline labels. Keep the instance label so one idle replica cannot
hide another replica at capacity.

```promql
100 * nomarch_tracked_events / (nomarch_tracking_limit_events > 0)
```

For the remaining slots at the last scrape, use the same filter.

```promql
(nomarch_tracking_limit_events > 0) - nomarch_tracked_events
```

These readings describe the most recent observation. New work may
already be waiting when a client sends the next batch. Prometheus
stores these gauge values as floating-point numbers. Check unusually
large integer limits directly in the configuration if exact digits matter.

In [Nomarch UI](https://github.com/AndrewScibek/nomarch-ui/blob/master/docs/operations.md#where-the-limit-comes-from),
choose **Pipelines**, select a name and inspect **ID capacity**. The UI
uses the measured settings when available. If the local file differs,
it shows which values came from the file.

To compare several pipelines, start in
[**Pipelines → Capacity**](https://github.com/AndrewScibek/nomarch-ui/blob/master/docs/operations.md#compare-id-capacity)
and sort by **Free slots**. A full window can have zero refusals if
every new check-in belongs to an existing ID. The reverse is possible
too. We saw four free slots and one refusal after a rollout's IDs
expired. Select the count under **ID refusals** to inspect the last
interval when the server turned away a batch at that limit.

## Read the dashboard during and after a burst

Select one instance in [Grafana](grafana.md). Compare its pipeline
counts and process memory over the same time range. For example,
these queries cover the last hour of one onboarding instance. Adapt
the labels to your scrape target.

```promql
max_over_time(nomarch_tracked_events{job="nomarch",instance="127.0.0.1:18081",pipeline="tenant-onboarding"}[1h])
```

```promql
increase(nomarch_limit_rejected_total{job="nomarch",instance="127.0.0.1:18081",pipeline="tenant-onboarding"}[1h])
```

```promql
max_over_time(process_resident_memory_bytes{job="nomarch",instance="127.0.0.1:18081"}[1h]) / 1024 / 1024
```

| Observation | Next check |
| --- | --- |
| Rejections rise below the visible cap | Compare batch size with free slots. Check client attempts too. Rejected UUIDs never enter the added counter. |
| The queue fills before the ID limit | Check the stdout consumer, batch size and a wave of simultaneous expiries. |
| Tracked IDs reach zero and RSS stays high | Check **all** pipelines and queues on that instance. Send several comparable bursts in a disposable environment and compare the peaks and post-expiry readings. |
| RSS keeps growing after equivalent bursts | Keep the trial running long enough to check for a plateau. Record traffic, request sizes, log throughput and allocation profiles before attributing it to a leak. |

A scrape can miss a short peak. Process RSS includes all pipelines,
HTTP buffers, queues and the allocator. In Kubernetes, measure the
container too. Resource requests influence scheduling. Hitting a
memory limit can terminate a process and discard its live windows.
The [Kubernetes resource guide](https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/)
also covers memory-backed volumes. Test with the actual logging setup
and leave room above the measured high-water mark.

## Why one burst can be misleading

The same Nomarch release handled three bursts of one million IDs in
one process. Every ID missed a required service. The test waited for
expiry between bursts and verified every individual report for each
burst. The final scrape confirmed zero tracked IDs and no queued batches.

![After the first burst the default allocator retained 33.45 MiB. By the third it retained 9.86 MiB. Fixing the trim threshold saved less memory on later bursts.](diagrams/burst-memory.svg)

| Burst | Default RSS after expiry | Fixed threshold RSS after expiry |
| --- | ---: | ---: |
| First | 33.45 MiB | 5.92 MiB |
| Second | 8.41 MiB | 6.29 MiB |
| Third | 9.86 MiB | 6.76 MiB |

These are medians of six processes per setting on Linux with glibc 2.39.
The default allocator returned much of the initially retained memory on
its own. The throughput and CPU cost also matter. Across the three bursts,
fixing the threshold reduced peak process RSS from 60.80 to 51.40 MiB.
It used more CPU in **all six pairs**. The median paired changes were
**+7.5% CPU per check-in**, **+10.6% HTTP p95 latency** and **−2.1%
accepted check-ins per second**. Individual timings varied substantially.
See the [full results and outlier](benchmarks/glibc/README.md).
A [second run](benchmarks/glibc/README.md#cross-check-with-the-public-runner)
confirmed lower peak and final RSS in every pair. Its CPU cost rose in
four of six pairs.

**Keep the default as a starting point.** For a service that is constrained
by memory between bursts, test the tradeoff on the intended runtime.
glibc normally adjusts its thresholds as allocation patterns change.
Setting `MALLOC_TRIM_THRESHOLD_=131072` fixes the threshold at 128 KiB
and disables dynamic adjustment. It controls when the allocator can
return free memory. Process size can still grow. See the
[GNU allocator manual](https://sourceware.org/glibc/manual/latest/html_node/Memory-Allocation-Tunables.html)
and [mallopt(3)](https://man7.org/linux/man-pages/man3/mallopt.3.html).
Other allocators can behave differently.

## Try the comparison locally

Check out the [private examples repository](README.md#run-the-examples)
next to `nomarch` for the glibc wrapper.

Use a disposable Linux environment with glibc, Python 3.10+ and a
release build. The [wrapper](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/monitoring/trim-128k.sh)
changes the allocator setting only for the second executable. The
[runner](../scripts/compare.py) starts both versions on loopback with
temporary configs. It never targets an existing Nomarch listener.

```sh
cargo build --release --locked
getconf GNU_LIBC_VERSION
(
  unset MALLOC_TRIM_THRESHOLD_
  python3 -B scripts/compare.py target/release/nomarch ../nomarch-examples/examples/monitoring/trim-128k.sh \
    --mode missing --events 100000 --batch 5000 --window 2 --cycles 3 --trials 2
)
```

Start small. Check `peak_KiB` and `drained_KiB` alongside
`cpu_ns_per_checkin`, `accepted_per_s` and `p95_ms`. Try
`--mode complete` for successful workers or `--mode shuffled` for
out-of-order delivery. To match the large repeated workload, use
`--events 1000000 --cycles 3 --trials 6`. Allow space for millions of
lines in temporary files. The two-second test window assumes the
client can submit each burst before expiry. Increase it if needed
and record the difference.

A useful result covers the whole service lifetime. Compare the first
burst, later bursts and the idle periods on the same build, then repeat
with realistic logging, concurrency, container limits and deadlines.
