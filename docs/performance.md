# Performance and upstream comparison

[Use cases](use-cases.md) · [Run the example](../README.md) · [Tracker design](design.md) · [Operations](operations.md)

## Which numbers apply to my deployment?

If you run the server from the combined repository at `41c32d1`, see
the [comparison across eleven workloads](benchmarks/integrated/README.md).
Ordered batches with two short tags used 18.6% less CPU per check-in
on the candidate, with 2.7% higher peak resident memory. With one ID
per POST, the paired CPU change was +1.3%. The [chart](benchmarks/integrated/cpu.svg)
shows how much the results varied across twelve rounds.

For workers sending tags you plan to discard, see the [separate decoder
measurements](benchmarks/tag-validation/README.md). With 32 quiet
pipelines, [serving a Prometheus scrape](benchmarks/server-scrapes/README.md)
took 74 µs of server CPU, down from 297 µs. The [dashboard collector](../ui/docs/collector.md)
does additional work to validate and decode that response.

For new installations the original comparison below explains the
changes since the archived version. The [benchmark index](benchmarks/README.md)
also covers logging costs and batching choices.

## What changed

The comparison uses the `badtuple/nomarch` snapshot `9d4a6b0` preserved in
Nomarch's Git history. That version has a 10,000-batch queue per pipeline. Older
figures measured against a different queue size are not comparable here.

| Behavior | Upstream snapshot | Optimized Nomarch |
| --- | --- | --- |
| Required steps complete | Report at expiry, subject to startup grace | Report once on completion, retain the ID through its deadline |
| Missing step | ID and service mask | ID, mask and names of missing required services |
| Invalid UUID in a batch | Skip the invalid ID | Reject the whole batch with HTTP 400 |
| Unknown pipeline or service | HTTP 200 with an error body | HTTP 404 |
| Backlog | Blocking send into 10,000 slots | 64 slots, HTTP 503 on overload, optional per-pipeline ID limit |
| Tracking | Merge on a timer and scan active IDs | Indexed updates, ordered expiry groups and bulk removal |
| Observability | stdout logs | Buffered stdout, optional success lines, Prometheus metrics |

## How workload changes the result

Batching is where the optimized build helped most on this host. With
2,500 IDs per POST, the server spent **80.5% less CPU per check-in** on
ordered completions than the archived upstream snapshot. With one ID
per POST the savings fell to **7.2%**, and the client saw fewer accepted
check-ins per second.

![Six paired bars show CPU savings and acceptance-rate changes. Batched workloads improved on both measures. One ID per request lost 11 percent of the upstream acceptance rate.](diagrams/workloads.svg)

One check-in means one UUID observed by one service. A single HTTP
request can contain many check-ins. The chart compares medians from
[208 verified trials](benchmarks/README.md). The two columns measure
different parts of the work. Server CPU includes processing and expiry.
Acceptance rate ends at the final HTTP response in each burst.

A [separate comparison of JSON layouts](benchmarks/request-layouts/README.md)
tests two later Nomarch builds. Indented batches of 5,000 IDs used 11%
less CPU with the newer decoder. Compact JSON results varied by run order.

## Reporting completions

Each trial sent 100,000 distinct UUIDs to two required services. Each
2,500-ID batch went to A and then B in the same order, with successful
reports enabled. All 200,000 check-ins were accepted. Each trial produced
100,000 completion reports with the right UUIDs and masks, and recorded
100,000 expiries in total.

| [Ordered batches](benchmarks/complete.csv) | CPU ns/check-in ↓ | Peak MiB ↓ | Accepted check-ins/s ↑ | HTTP p95 ms ↓ |
| --- | ---: | ---: | ---: | ---: |
| Upstream `9d4a6b0` | 862.26 | 17.40 | 1,384,534 | 2.719 |
| Earlier build `83d0e54` | 751.69 | 10.91 | 2,034,116 | 1.804 |
| Intermediate `2789bc7` | 262.03 | 10.42 | 2,290,747 | 1.405 |
| Optimized `f984f3b` | 168.54 | 8.89 | 2,553,285 | 1.208 |

[Shuffling B after all of A](benchmarks/shuffled.csv) raised the
optimized CPU cost to 245.46 ns/check-in, compared with 885.96 upstream.
The [adjacent-record shortcut](design.md) helps when services preserve
batch order. Random delivery still uses exact UUID lookups.

For [one complete ID](benchmarks/visibility.csv), the first visible
completion took a median **0.46 ms** on the optimized build and **3,820 ms**
on the archived build. The earlier build already reported completions
immediately and measured 0.39 ms. The timer starts when the client sends
B. The client checks stdout after the response and then polls at roughly
one-millisecond intervals. The legacy result depends on where the request
lands relative to its expiry timer. These timings describe one phase of
a two-second window.

## Small requests

For [256 IDs sent one at a time](benchmarks/small-256.csv), the client
made 512 sequential requests with one outstanding at a time. The
optimized build accepted 3,340 check-ins/s versus 3,754 upstream.
HTTP p95 rose from 0.373 to 0.476 ms. The optimized build wrote completion
lines as it worked while the upstream build deferred reporting to expiry.
This test includes the HTTP client and scheduling overhead. It cannot
attribute the difference to any single change.

If latency allows, collect several UUIDs for the same pipeline and service
in a request. Put a time limit on that buffer too. Waiting to fill a
batch can cost more than the HTTP time you save, especially near the
[deadline](operations.md#deadlines-and-retries). The [webhook comparison](batching.md)
measures both the request and the wait before it leaves the client.

## Reporting missing events

For this workload only service A checked in. At expiry each build had to
write a loss report for every ID. A processor that quietly dropped reports
would appear cheaper, so the harness checked the actual UUIDs and masks.

![For 100,000 losses, CPU per check-in falls from 1,052 to 249 ns and peak memory falls from 16.81 to 9.06 MiB compared with upstream.](diagrams/loss-cost.svg)

The [individual trials](benchmarks/missing.csv) include processor CPU
through expiry. The medians are 76% lower for CPU and 46% lower for peak
RSS than upstream. The earlier build already named the missing
services, but spent more CPU on this workload than upstream. Batching
reports cut the process-wide write count from 100,040 on `83d0e54` to
318 while preserving all 100,000 individual loss lines.

### When the missing workers vary

The previous loss test repeats a single service mask. A real incident
can affect different workers on each UUID. In a
[separate comparison of report writers](benchmarks/reporting/README.md)
with 511 different missing combinations, the revised writer used
33.5% less CPU per check-in in the median pair. Uniform completion
reports used 11.9% more in the same campaign. The results depend on
the pattern of check-ins. See the per-workload data and same-binary
controls before extrapolating these changes to your traffic.

## Memory across repeated bursts

A [startup trial](benchmarks/ingest.csv) admitted 300,000 IDs at A
while loss reporting was suppressed. This isolates tracking and expiry
from individual loss output. Peak RSS was 17.86 MiB on the optimized
build and 47.73 MiB upstream. The verifier required 300,000 expiries and
no event lines.

For the [repeated-burst test](benchmarks/cycles.csv), one process
handled four bursts of 350,000 IDs. Each burst expired fully before the
next one began. Every trial verified 1.4 million individual loss reports.

| Four bursts | Peak MiB ↓ | Drained MiB ↓ | CPU ns/check-in ↓ | Accepted check-ins/s ↑ | HTTP p95 ms ↓ |
| --- | ---: | ---: | ---: | ---: | ---: |
| Upstream | 59.45 | 59.45 | 993.91 | 2,233,396 | 2.562 |
| Earlier build | 30.30 | 30.30 | 1,147.06 | 3,172,966 | 2.143 |
| Intermediate | 30.63 | 30.45 | 322.69 | 3,544,764 | 1.574 |
| Optimized | 21.42 | 10.02 | 188.72 | 3,258,163 | 2.116 |

The optimized build held 67% less resident memory after draining than the
intermediate build. Its acceptance rate was 8.1% lower and its p95 was
34.4% higher in the same comparison.
RSS can stay elevated after records expire because the allocator retains
pages for reuse. A [separate allocator comparison](capacity.md#why-one-burst-can-be-misleading)
tracks three million-ID bursts in the same process, including the CPU
cost of returning memory sooner.

## Why the verifier checks IDs

A separate upstream trial counted 100,000 expiries but produced only
22,501 expected loss reports. The harness rejected that trial. In three
controlled repetitions, two 1,000-ID batches arrived on either side of
a wall-clock second within one processor tick. Upstream reported 1,001,
1,000 and 1,000 of the 2,000 IDs. The optimized build reported all 2,000
each time. Both reported every ID in a same-second control.

The legacy implementation appends a hash map's values in arbitrary order,
then removes the entire prefix through the last expired position. That
can remove younger records before reporting them. Nomarch keeps records
in first-observation order and expires only the due prefix.

The first archived trial of 2,000 IDs sent one per request also failed.
It recorded 2,000 expiries but missed **446 completion reports**. That
trial contributes no performance numbers. The 256-ID control above is a
separate, shorter workload that passed verification for every build.

## Reproduce

The main run used Linux x86-64 under WSL2, an Intel Core i7-14700F,
Rust 1.100.1 release builds, one active and one idle pipeline, a two-second
window and a sequential loopback client. Each batch used seeded UUIDs.
Each build ran in eight fresh processes per workload, four for the
repeated bursts, with the first build rotating each round. The server
used logical CPUs 0, 2, 4 and 6, and the client used 12. Other host
activity can change throughput and tail latency.

Run these commands in Bash from a full clone with the original history,
a stable Rust toolchain, Python 3.10+ and Linux `/proc`. Select available
CPU IDs on your system or remove both affinity settings. The
[build script](../scripts/build-comparison.sh) builds each locked release
from local Git objects. The disposable upstream copy changes only its
fixed bind address to honor `NOMARCH_BIND`. The optimized binary comes
from the current checkout's HEAD. Use `7a88585` for the measured release
code, which also includes a later concurrency test.
In `bins`, `master` is the [name of the measured executable](benchmarks/README.md#builds).
Run the commands from `main` to compare its current code.

```bash
work=$(mktemp -d)
./scripts/build-comparison.sh "$work/builds"
runner="$PWD/scripts/compare.py"
cd "$work/builds"
bins=(upstream master)
if [[ -x start ]]; then bins+=(start); fi
bins+=(optimized)

compare_builds() {
  taskset -c 12 python3 -B "$runner" --server-cpus 0,2,4,6 \
    --align --allow-shutdown-stderr upstream "$@" "${bins[@]}"
}
compare_builds --mode complete --trials 8 > complete.csv
compare_builds --mode shuffled --trials 8 > shuffled.csv
compare_builds --mode missing --trials 8 > missing.csv
compare_builds --mode ingest --trials 8 --events 300000 --batch 5000 > ingest.csv
compare_builds --mode complete --trials 8 --events 256 --batch 1 > small-256.csv
compare_builds --mode complete --trials 8 --events 1 --batch 1 > visibility.csv
compare_builds --mode missing --trials 4 --events 350000 --batch 5000 --cycles 4 > cycles.csv
```

The [runner](../scripts/compare.py) rejects unexpected HTTP responses,
duplicate or missing reports, wrong masks and incorrect expiry counts.
The `--align` option starts bursts 100 ms into a wall-clock second to
reduce exposure to the legacy expiry bug. Every ID is still verified.
The archived worker sometimes logged a channel disconnect after SIGTERM
once its work had drained. The diagnostic flag records shutdown stderr
for that binary only. Errors during the measurement remain fatal.

An [earlier run without alignment](benchmarks/initial-complete.csv)
measured 2.65 million ordered check-ins/s for the optimized build versus
2.00 million upstream. The new run measured 2.55 million versus 1.38
million. The direction of the improvement held, but its size varied.
Use [the raw trials and field definitions](benchmarks/README.md) to
compare workloads that resemble your traffic.
