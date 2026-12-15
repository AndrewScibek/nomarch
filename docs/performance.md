# Performance and upstream comparison

[Use cases](use-cases.md) · [Run the example](../README.md) · [Tracker design](design.md) · [Operations](operations.md)

## What changed

The comparison uses the `badtuple/nomarch` snapshot `9d4a6b0` in this
fork's history. That version has a 10,000-batch queue per pipeline. Older
figures measured against a different queue size are not comparable here.

| Behavior | Upstream snapshot | Optimized fork |
| --- | --- | --- |
| Required steps complete | Report at expiry, subject to startup grace | Report once on completion, retain the ID through its deadline |
| Missing step | ID and service mask | ID, mask and names of missing required services |
| Invalid UUID in a batch | Skip the invalid ID | Reject the whole batch with HTTP 400 |
| Unknown pipeline or service | HTTP 200 with an error body | HTTP 404 |
| Backlog | Blocking send into 10,000 slots | 64 slots, HTTP 503 on overload, optional per-pipeline ID limit |
| Tracking | Merge on a timer and scan active IDs | Indexed updates, ordered expiry groups and bulk removal |
| Observability | stdout logs | Buffered stdout, optional success lines, Prometheus metrics |

## Reporting missing events

For this workload only service A checked in. At expiry each build had to
write a loss report for every ID. A processor that quietly dropped reports
would appear cheaper, so the harness checked the actual UUIDs and masks.

![For 100,000 losses, CPU per check-in falls from 1,052 to 249 ns and peak memory falls from 16.81 to 9.06 MiB compared with upstream.](diagrams/loss-cost.svg)

The [individual trials](benchmarks/missing.csv) include processor CPU
through expiry. The medians are 76% lower for CPU and 46% lower for peak
RSS than upstream. The fork's original master already named the missing
services, but spent more CPU on this workload than upstream. Batching
reports cut the process-wide write count from 100,040 on fork master to
318 while preserving all 100,000 individual loss lines.

## Reporting completions

Each trial sent 100,000 distinct UUIDs to two required services, 2,500
IDs per POST, with the default reporting policy. One check-in means one
UUID reported by one service. These are medians of eight fresh processes
per binary with a rotated order on Linux x86-64, Rust 1.100.1. All
200,000 check-ins were accepted, all IDs produced the expected report
and mask exactly once and 100,000 expiries were counted in every trial.

| Ordered batches | CPU ns/check-in ↓ | Peak MiB ↓ | Accepted check-ins/s ↑ | HTTP p95 ms ↓ |
| --- | ---: | ---: | ---: | ---: |
| Upstream `9d4a6b0` | 679.33 | 16.72 | 2,003,173 | 1.417 |
| Fork master `83d0e54` | 584.98 | 11.13 | 2,502,492 | 1.402 |
| Intermediate `2789bc7` | 221.87 | 10.30 | 2,585,888 | 1.158 |
| Optimized `f984f3b` | 152.61 | 9.00 | 2,652,717 | 1.349 |

CPU includes server work through expiry. Acceptance rate measures one
loopback HTTP client through the last response. It excludes the subsequent
wait for expiry. These are different measurements. Peak memory includes
startup. The intermediate build had a lower ordered p95. Idle RSS on the
optimized build was 5.38 MiB versus 5.13 MiB upstream.

Shuffling the second service's UUIDs raised the optimized CPU cost to
208.69 ns/check-in, compared with 699.82 upstream. The adjacent-record
shortcut helps when services preserve batch order. Random delivery still
uses exact UUID lookups.

## Why the verifier checks IDs

A separate upstream trial counted 100,000 expiries but produced only
22,501 expected loss reports. The harness rejected that trial. In three
controlled repetitions, two 1,000-ID batches arrived on either side of
a wall-clock second within one processor tick. Upstream reported 1,001,
1,000 and 1,000 of the 2,000 IDs. The optimized fork reported all 2,000
each time. Both reported every ID in a same-second control.

The legacy implementation appends a hash map's values in arbitrary order,
then removes the entire prefix through the last expired position. That
can remove younger records before reporting them. The fork keeps records
in first-observation order and expires only the due prefix.

## Reproduce

Use a full clone with the original history, a stable Rust toolchain, Python
3.10 or newer and Linux with `/proc`. The [build script](https://github.com/AndrewScibek/nomarch/blob/f1ce8d4d1723ab5755f68291a96638d06a79199d/scripts/build-comparison.sh)
extracts local Git objects and builds each locked release separately.
The disposable upstream copy changes only its fixed bind address to honor
`NOMARCH_BIND`. No benchmark contacts a running Nomarch deployment.

```sh
./scripts/build-comparison.sh /tmp/nomarch-builds
python3 -B scripts/compare.py --mode complete --trials 8 \
  --allow-shutdown-stderr /tmp/nomarch-builds/upstream \
  /tmp/nomarch-builds/upstream /tmp/nomarch-builds/master \
  /tmp/nomarch-builds/start /tmp/nomarch-builds/optimized
```

Omit `start` if the intermediate commit is unavailable. The
[comparison script](https://github.com/AndrewScibek/nomarch/blob/f1ce8d4d1723ab5755f68291a96638d06a79199d/scripts/compare.py) fails on unexpected responses,
reports or expiry counts. The legacy version can panic when a worker's
sender disconnects after SIGTERM. The flag records these diagnostics
after measurement and keeps errors during the run fatal. Use `--align`
to start each burst 100 ms into a wall-clock second.
