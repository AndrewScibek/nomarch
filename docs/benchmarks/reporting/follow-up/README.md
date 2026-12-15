# Where did the report writer save CPU?

[Initial comparison](../README.md) · [Server performance](../../../performance.md) · [Recalculate the results](summarize.py)

The gain depends on how often the text at the end of a report changes.
With one recurring loss, Nomarch can reuse that text. With hundreds of
different combinations of missing workers, the original cache replaces
entries often. The [candidate writer](../../../../src/processor/reports.rs)
quotes service names once per pipeline and updates the mask alone when
the required names stay the same.

A useful case is an HTTP fan-out with nine required workers. The candidate
spent **102 ns per loss** on the tracker threads during expiry, down from
**341 ns**. Process CPU over the full trial fell **24%**. The HTTP p95
went **up 13%**. The requests had already finished by the time the losses
were printed, so lower expiry cost alone cannot explain request latency.

## Burst traffic

Each [burst trial](burst.csv) sent 100,000 IDs through one pipeline.
The tracker column covers both processor threads from before expiry
until after the last report. It includes removing IDs, formatting lines
and writing them. Process CPU covers the entire run from the first
submission through the drain. Accepted/s counts check-ins.

| Pattern | Pairs | Tracker CPU per loss | Process CPU per ID | Accepted/s | HTTP p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Tenant onboarding, two masks | 6 | −0.08% | −9.87% | −1.31% | +2.60% |
| GitHub checks, two masks | 4 | −1.71% | +2.94% | +3.00% | −7.81% |
| SaaS export, two masks | 4 | −0.95% | −2.92% | +12.70% | −18.99% |
| One missing worker, first run | 4 | +42.20% | +19.68% | +3.84% | −3.29% |
| One missing worker, repeat | 6 | +0.87% | −8.45% | +14.51% | −20.51% |
| Optional steps, 256 masks | 4 | −72.71% | −29.13% | +4.56% | +1.84% |
| Fan-out, 511 missing lists | 4 | −68.12% | −23.93% | −3.82% | +12.70% |
| Mixed, 70% complete | 4 | −67.32% | −13.29% | −10.91% | +3.46% |

The last three workloads reduced tracker CPU in all 12 pairs. In the
first three, the two masks already fit separate cache slots. The small
differences in their tracker CPU change direction across runs.

A build ran on other cores during part of the first cost experiment.
The one-worker case showed a large order effect. With the control first,
tracker CPU increased 116%. With the candidate first it fell 18%.
Repeating this test without the build reversed those signs and brought
the overall median close to zero. Both runs are included.

For mixed traffic the sender paused 35 ms before the last required
service. The submission rate excludes the pause. Process CPU from that
final group of HTTP requests through the pre-expiry sample fell 43.27%
per completed ID. That interval also includes serving those requests.

## Uniform successes

The [completion trials](complete.csv) increased the workload from
100,000 to 300,000 IDs. Each batch went to worker A and then B.
All completed immediately. The tracker measurement here ends **before**
expiry. The same-binary rows compare two runs of the control.

| Comparison | Pairs | Tracker CPU per ID | Process CPU per ID | Accepted/s | HTTP p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Candidate vs control | 8 | +2.51% | −1.77% | −5.53% | −0.91% |
| Control vs itself | 4 | −1.35% | +0.05% | +14.88% | −5.82% |

The larger trial did not reproduce the initial 11.9% increase in process
CPU. Tracker CPU was still higher in six of eight pairs. The first and
second run positions give different answers for both CPU measures. The
14.88% acceptance change between identical binaries illustrates why a
single short trial is a poor guide to throughput.

## Traffic during expiry

Each [paced trial](paced.csv) sent 50 groups of 4,000 new IDs, about
one group every 200 ms. Eight optional workers checked in for different
subsets. The final required worker reported 2,200 of every 4,000 IDs.
This produced 110,000 completions and 90,000 losses per process.
The two-second window put expiries inside the ten seconds of traffic.
The capped run allowed 100,000 retained IDs and never hit the cap.

| Pipeline | Pairs | Tracker CPU per ID | Process CPU per ID | HTTP p95 | HTTP p99 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Uncapped | 6 | −22.39% | −2.01% | +1.32% | +8.70% |
| Capped | 6 | −18.75% | −4.00% | −3.49% | −1.06% |

Tracker CPU fell in all 12 pairs across the full run. Process CPU
depended on order. For the capped runs it rose 18.90% with the control
first and fell 16.50% with the candidate first. The fixed arrival pace
tests cost at about 20,000 new IDs per second. It does not measure
maximum throughput. The uncapped p99 increase warrants checking on a
representative deployment before relying on this change.

## Check the arithmetic

From the repository root, run the following with Python 3.10 or later.

```sh
python3 -B docs/benchmarks/reporting/follow-up/summarize.py
```

The three CSVs retain one row per process. The script verifies order,
workload counts and CPU units, then computes `100 × (second / control − 1)`
within each pair. Here `second` means the comparison binary even when it
ran first. The tables show medians of these changes. The script also
prints the middle 50%, the number of decreases, and separate results
for each order. The paced files combine two blocks of two and four
pairs per mode. Pair numbering starts again in each block.

The 120 processes handled 62,956,888 check-ins in 19,352 HTTP requests.
The 19,200,000 IDs produced 10,400,000 completions and 8,800,000 losses.
The harness checked responses, metrics, UUIDs, masks and missing names
before discarding full logs. The stored rows support recalculation of the
reported changes. They cannot reconstruct every request or report.

The control and candidate use the same builds as the
[initial comparison](../README.md#reproduce). Linux process clocks
measure total CPU. Per-thread `schedstat` readings cover the two processor
threads, including one idle pipeline. For burst and completion trials,
the pre-expiry sample was 1.72 seconds after sending began. The last CPU
sample was 3.25 seconds after the final response. HTTP timings include
loopback and server admission. No client-side batching delay is included.
