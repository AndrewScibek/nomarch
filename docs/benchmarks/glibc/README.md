# Memory after a burst on glibc

[Capacity guide](../../capacity.md) · [Other benchmarks](../README.md) · [Comparison runner](../../../scripts/compare.py)

These trials compare **two ways to run the same executable**. They use
the release code from [7a88585](https://github.com/AndrewScibek/nomarch/commit/7a885854f90a5d3d8e2b460c53991955ac2ce481)
on x86-64 Linux with glibc 2.39. `stock` used the allocator defaults.
`trim-128k` set `MALLOC_TRIM_THRESHOLD_=131072` only for the child
process. This setting is specific to glibc. See the
[GNU allocator guide](https://sourceware.org/glibc/manual/latest/html_node/Memory-Allocation-Tunables.html).

## Results

Each row compares six fresh process pairs. The RSS numbers are medians
for each setting, in MiB. Each percentage is the median of the six
within-pair changes. A ratio of the two column medians answers a different
question and can even have the opposite sign.

| Workload | Peak RSS, stock → fixed | Final RSS, stock → fixed | CPU per check-in | Accepted/s | HTTP p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [1M missing](missing-1m.csv) | 51.38 → 50.52 | 33.43 → 5.98 | +4.0% | +4.4% | −15.4% |
| [1M complete](complete-1m.csv) | 51.42 → 50.58 | 33.41 → 5.99 | +5.7% | +2.0% | −7.0% |
| [350k shuffled](shuffled-350k.csv) | 20.43 → 19.99 | 7.08 → 6.02 | +4.1% | +1.4% | +4.5% |
| [Three 1M missing bursts](repeated-1m.csv) | 60.80 → 51.40 | 9.86 → 6.76 | +7.5% | −2.1% | +10.6% |

The fixed setting retained less memory in all 24 pairs. It used more
CPU in all six repeated-burst pairs, with changes from +6.7% to +148.5%.
In the first pair CPU rose from 175.211 to 435.405 ns per check-in and
HTTP p95 rose from 1.80 to 3.69 ms. That outlier remains in the data.
Six trials do not establish which timing changes will repeat elsewhere.

The [per-burst readings](by-burst.csv) show why the final column of a
single process trial can be misleading. In the repeated workload, default
RSS after the first drain was 33.45 MiB. After the second it was 8.41
MiB. The peak reached 60.80 MiB. Size for the live peak and measure
recovery separately.

## What each process did

1. Start an uncapped two-service pipeline and an idle control pipeline.
   Use a two-second window and the default individual completion logs.
   Pin the server to four logical CPUs and the client to a separate CPU.
   Reverse the execution order on alternate pairs.
2. Wait for HTTP health and allow 2.25 seconds for startup suppression.
   Use one persistent loopback connection per burst. Send 5,000 UUIDs per
   POST and require `200 {}`. For a missing workload send only A.
   For complete, send each batch to A then B. For shuffled, send all of
   A then the same UUIDs in a shuffled order to B.
3. Write reports to a temporary file. Sample process RSS at the last
   response, 200 ms later and 4.5 seconds after that response. For a
   repeated run, reconnect and reuse the UUID set after each drain.
4. Check the individual UUIDs, masks and processor tick counts against
   the expected set for each burst. Check the [final Prometheus sample](final-counters.csv)
   for each pipeline, including no queued batches, tracked IDs,
   rejections or suppressed expiries. The 48 processes verified 72
   bursts and 64.2 million individual reports.

The tests use the workload generator and report verifier in
[compare.py](../../../scripts/compare.py). The extra per-burst samples
and final Prometheus checks came from a separate measurement run. The
[public command](../../capacity.md#try-the-comparison-locally) uses the
same workload and deadline, waits four seconds on startup for compatibility
with older builds and emits whole-process statistics.

## Cross-check with the public runner

A second [six-pair run](public-runner.csv) used the command below.
The wrapper is in the [private examples checkout](../../README.md#run-the-examples).
Choose logical CPUs available on the test host. The chosen IDs keep
the client on a different CPU from the four server CPUs.

```sh
(
  unset MALLOC_TRIM_THRESHOLD_
  taskset -c 22 python3 -B scripts/compare.py \
    target/release/nomarch ../nomarch-examples/examples/monitoring/trim-128k.sh \
    --server-cpus 14,16,18,20 --mode missing --events 1000000 \
    --batch 5000 --window 2 --cycles 3 --trials 6
)
```

All 12 processes passed verification for three million loss reports
each. The fixed setting again reduced peak and final RSS in all six
pairs. Median peak RSS went from 59.91 to 50.95 MiB and final RSS from
9.71 to 6.58 MiB. Median paired changes were +3.1% for CPU, +14.1%
for HTTP p95 and −4.8% for accepted check-ins per second. CPU rose in
four pairs. The size of the timing effect varied more than the memory
effect. The CSV includes six trials and a summary row for each path
in the [standard runner format](../README.md#reading-a-row).

## Read the files

- [Final counters](final-counters.csv) contains two rows per process,
  one for `active` and one for `idle`. Add the `nomarch_` prefix to
  measurement columns to recover the metric names. All values on the
  idle pipeline should be zero.
- `pair` identifies two fresh processes. `position` is their execution
  order. `cycles` counts bursts within a process. `cycle` in
  [by-burst.csv](by-burst.csv) identifies one of those bursts.
- `checkins` counts UUID observations. A complete run has twice as many
  check-ins as reports. `accepted_per_s` excludes idle waits.
- `p50_ms`, `p95_ms` and `p99_ms` are nearest-rank HTTP round trips over
  all POSTs for the row. `cpu_drained_ns_per_checkin` includes the whole
  server process through expiry. `writes` counts process-wide write
  syscalls, including writes other than event lines.
- `idle_KiB` is the RSS before the first burst. `live_KiB` is the median
  of the 200 ms readings. `peak_KiB` is the largest sampled RSS or Linux
  high-water mark. `drained_KiB` is the final 4.5-second reading.
  In the per-burst file, `high_water_KiB` includes earlier bursts in
  that process. Divide KiB by 1,024 for MiB.

## Recompute the changes

Run this in the repository root with Python 3.

```sh
python3 - <<'PY'
import csv
from pathlib import Path
from statistics import median

root = Path("docs/benchmarks/glibc")
for case in ("missing-1m", "complete-1m", "shuffled-350k", "repeated-1m"):
    with (root / (case + ".csv")).open() as source:
        rows = {(int(r["pair"]), r["binary"]): r for r in csv.DictReader(source)}
    print(case)
    for key in ("peak_KiB", "drained_KiB", "cpu_drained_ns_per_checkin",
                "accepted_per_s", "p95_ms"):
        pairs = [(float(rows[i, "stock"][key]), float(rows[i, "trim-128k"][key]))
                 for i in range(1, 7)]
        changes = [fixed / stock - 1 for stock, fixed in pairs]
        print(key, f"{median(changes):+.1%}")
PY
```
