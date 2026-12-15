# Benchmark data

[Results and limitations](../performance.md) · [Runner](../../scripts/compare.py) · [Build script](../../scripts/build-comparison.sh)

Choose the measurement that matches the decision you need to make.

| Question | What to compare |
| --- | --- |
| Where did server CPU change, and what happened to memory? | [Eleven HTTP workloads and four server revisions](integrated/README.md) with matched request streams and a [chart of the paired changes](integrated/cpu.svg) |
| How long should a webhook sender hold a batch? | [Batch size and flush delay](../batching.md) for a steady stream and a backlog, plus the [raw trials](webhook-batches/trials.csv) |
| Does JSON layout matter? | [Compact, spaced and indented requests](request-layouts/README.md) with metadata before or after the IDs |
| Which log lines can I turn off? | [Four logging policies](log-output/README.md) on the same binary, including their effect on bytes sent to stdout |
| Where does the cost of logging a tagged batch come from? | [Formatting UUIDs in isolation and over HTTP](metadata/README.md), including a second run with shuffled requests |
| Do unused tags still cost CPU? | [String validation over HTTP and under Valgrind](tag-validation/README.md) with logging disabled, mixed and enabled |
| What if a different worker misses each job? | [Report writer costs](reporting/README.md) and a [follow-up](reporting/follow-up/README.md) that separates tracking from expiry |
| Why is the server still using memory after a burst? | [Live IDs, capacity and resident memory](../capacity.md) and the [glibc experiment](glibc/README.md) |
| How much CPU does polling cost the server? | [Serving Prometheus scrapes](server-scrapes/README.md) with 2, 32 or 128 pipelines, including changes to batch timing histograms |
| How much work does the dashboard do when nothing changes? | [Polling a quiet or busy server](../../ui/docs/collector.md) and [serving a browser refresh](../../ui/docs/performance.md) |

### Rebuild a recorded revision

The study names are fixed even if the default branch moves. Start
with a full clone of this private repository. If an intermediate
commit from [the runtime change](https://github.com/AndrewScibek/nomarch/pull/4)
is missing after a squash merge, fetch the recorded PR history once
from the Nomarch root.

```sh
git fetch https://github.com/AndrewScibek/nomarch.git refs/pull/4/head
git cat-file -t edb7d3b
git cat-file -t f830413
git cat-file -t f2d6c9d
```

Each check prints `commit`. The commands leave the worktree and the
current branch in place. The measurements below predate that change.

## Original server comparison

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

The labels are fixed for this comparison. The build script still names
the `83d0e54` executable `master`. A checkout of `main` uses that same
name when replaying the old CSV files. All source
came from local Git objects. A fresh clone can use `7a88585` to build
the optimized binary. Only a test file changed between `f984f3b` and
the merged release sources. The build script skips the optional
`start` label if the intermediate commit is unavailable.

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
