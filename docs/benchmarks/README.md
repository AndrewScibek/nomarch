# Benchmark data

[Results and limitations](../performance.md) · [Runner](../../scripts/compare.py) · [Build script](../../scripts/build-comparison.sh)

To see how much log volume and CPU each output costs, compare the
[four logging policies](log-output/README.md) on the same release.
For a comparison of allocator settings on one release, see the separate
[glibc experiment](glibc/README.md) and its per-burst readings.
For different ways to send the same webhook traffic, see the
[batching experiment](../batching.md) and its [raw trials](webhook-batches/trials.csv).
For the effect of whitespace and nested metadata on larger batches, see
the [request layout comparison](request-layouts/README.md).
The [metadata logging experiment](metadata/README.md) separates the
cost of formatting those UUIDs from HTTP, tracking and expiry. It
includes a second set of measurements for shuffled requests.
The [report writer comparison](reporting/README.md) varies which workers
check in and checks the full list of missing services for each UUID.

The main comparison contains 208 individual process trials across seven
workloads. Each CSV ends with one summary row per build. The first six
workloads below used eight fresh processes per build. The last used four.

| CSV | Mode | IDs per burst | IDs per POST | Bursts | Expected result per process |
| --- | --- | ---: | ---: | ---: | --- |
| [complete](complete.csv) | `complete` | 100,000 | 2,500 | 1 | 100,000 completions in paired batches |
| [shuffled](shuffled.csv) | `shuffled` | 100,000 | 2,500 | 1 | 100,000 completions with B shuffled after all of A |
| [missing](missing.csv) | `missing` | 100,000 | 2,500 | 1 | 100,000 losses missing B |
| [ingest](ingest.csv) | `ingest` | 300,000 | 5,000 | 1 | 300,000 expiries during startup suppression, zero individual reports |
| [small-256](small-256.csv) | `complete` | 256 | 1 | 1 | 256 completions from 512 requests |
| [visibility](visibility.csv) | `complete` | 1 | 1 | 1 | One completion timed from the last POST |
| [cycles](cycles.csv) | `missing` | 350,000 | 5,000 | 4 | 1,400,000 losses across four independent windows |

The main comparison starts each burst 100 ms into a wall-clock second.
The [initial ordered](initial-complete.csv) and [initial shuffled](initial-shuffled.csv)
files preserve a separate, earlier campaign without that alignment.
Keep the campaigns separate when calculating medians. The 2,000-ID
single-request trial that failed verification has no accepted timing row.
See [the failure investigation](../performance.md#why-the-verifier-checks-ids).

## Builds

| CSV label | Source used |
| --- | --- |
| `upstream` | Archived ancestor `9d4a6b0` with a disposable loopback bind change |
| `master` | Earlier Nomarch build `83d0e54` |
| `start` | Intermediate build `2789bc7` |
| `optimized` | Optimized release code `f984f3b`, merged in `7a88585` |

The labels are fixed for this comparison. In particular, `master` means
the earlier build, even when the current branch advances. All source
came from local Git objects. Only the intermediate label is
optional when rebuilding from a fresh clone after the squash merge.

## Reading a row

- `trial` counts from one. The runner rotates the first binary each round.
  The `median` row takes a separate median for each column, except for
  `shutdown_stderr`, which sums the number of affected trials.
- `checkins` counts UUID observations across all services and bursts.
  One UUID seen at A and B contributes two.
- `accepted_per_s` divides check-ins by time spent sending and receiving
  HTTP requests. It excludes the idle gaps between bursts.
- `p95_ms` is the nearest-rank 95th percentile of request round trips in
  that trial. The summary is the median of the per-trial percentiles.
- `cpu_ns_per_checkin` uses the server's process CPU clock across all
  threads through expiry. The interval includes idle time between bursts
  and the wait for the last processor tick. At tiny event counts the
  cost of idle workers is significant.
- `writes` is the process-wide Linux `syscw` delta. This includes writes
  other than report output.
- `idle_KiB` and `drained_KiB` are resident memory before and after the
  measurement. `peak_KiB` uses the largest observed high-water mark or
  endpoint RSS, including startup. Divide by 1,024 for MiB.
- `visible_ms` is the delay from sending the final check-in to observing
  the completion line. Polling starts after the HTTP response.
- `shutdown_stderr` is one if the process wrote diagnostics after the
  termination signal. The archived implementation sometimes reported a
  disconnected worker channel after all records had expired. Errors
  before shutdown fail a run.

## Recompute a comparison

From the repository root, this standard-library example checks the
reported medians and prints the percentage of CPU saved for each batched
workload and the small-request control.

```sh
python3 - <<'PY'
import csv
from pathlib import Path
from statistics import median

for name in ("complete", "shuffled", "missing", "ingest", "cycles", "small-256"):
    with Path("docs/benchmarks", name + ".csv").open() as f:
        rows = list(csv.DictReader(f))
    cpu = {}
    for build in ("upstream", "optimized"):
        group = [r for r in rows if r["binary"] == build]
        cpu[build] = median(float(r["cpu_ns_per_checkin"]) for r in group if r["trial"] != "median")
        saved = next(r for r in group if r["trial"] == "median")
        assert abs(cpu[build] - float(saved["cpu_ns_per_checkin"])) < 0.00001
    print(name, f"{1 - cpu['optimized'] / cpu['upstream']:.1%}")
PY
```
