# What does a dashboard poll cost?

[Operator guide](operations.md) · [Browser refresh costs](performance.md) · [Recorded trials](benchmarks/scrapes.csv) · [Recalculate](benchmarks/scrapes.py)

A quiet Nomarch process can still use CPU and memory. The UI checks
health and downloads the current metrics on every successful poll.
If all pipeline samples are identical, the collector can reuse their
decoded values and read the process statistics separately.

This page measures work inside the UI. The [server scrape study](../../docs/benchmarks/server-scrapes/README.md)
measures the other end of the request, including the cost of updating
one counter while every other pipeline stays quiet.

For **32 quiet pipelines**, the median time inside the collector fell
from **1.43 ms to 26 µs**. If one pipeline changed every poll, it took
**1.41 ms** and allocated 18% fewer bytes than before. At the default
five-second interval, both readings leave ample time for network I/O.
Choose the interval for the gaps you need to see, using the [coverage
guide](operations.md#explain-a-gap).

## What the collector can share

```mermaid
flowchart TD
    H["Check service identity and health"] -->|Pass| F["Fetch current metrics"]
    H -->|Failed request or health check| G["Record a gap"]
    F -->|Read error or oversized body| G
    F -->|Complete response| C{"Same pipeline bytes and only process lines left?"}
    C -->|Yes| P["Parse current process metrics"]
    C -->|No| A["Parse and validate the full response"]
    P -->|Invalid syntax| A
    P -->|Valid| R["Use saved pipelines with fresh process values"]
    A -->|Valid| S["Record a new reading"]
    A -->|Invalid| G
    R --> S
```

Suppose a webhook pipeline has 42 completed IDs. The next health check
passes and the server still reports 42. If CPU time advances from 7.0
to 7.5 seconds over a five-second interval, the UI can show zero new
completions **and** 0.1 cores. A fresh process start time still breaks
the interval. If the upstream drops the process metrics, those values
become unavailable.

- The [collector](https://github.com/AndrewScibek/nomarch/blob/f0749c19a0534f3456684f4bfd1fa4601819b3d1/ui/nomarch.go) checks every health response and keeps
  the version and timestamp for the current poll. The limits are 64 KiB
  for health and 8 MiB for metrics. A short read with an error fails the
  poll even if the preceding bytes could form a valid scrape.
- The [cache](https://github.com/AndrewScibek/nomarch/blob/f0749c19a0534f3456684f4bfd1fa4601819b3d1/ui/scrape_cache.go) remembers one validated block of
  `nomarch_` lines per upstream. It compares every byte, including labels,
  histogram buckets and settings. A different value, new pipeline,
  rearranged group or unexpected suffix takes the full decoder.
- The regular decoder checks raw histogram counts before the Prometheus
  parser converts them to integers. It reserves the space for finite
  bounds and counts once per histogram. The last `+Inf` bucket must equal
  the total batch count.
- The collector keeps at most one spare response buffer and one copy of
  the pipeline bytes, each capped at 1 MiB. A larger valid pipeline block
  uses the full decoder. Temporary reads, the decoded data and the
  [history](intervals.md) use additional memory. Once a reading enters
  history, its pipeline data stays immutable.

The [tests](https://github.com/AndrewScibek/nomarch/blob/f0749c19a0534f3456684f4bfd1fa4601819b3d1/ui/scrape_cache_test.go) compare changes and failures with
the full decoder. They cover concurrent reads, short chunks, read errors,
size limits, restarts, missing process statistics and a return to valid
data after a failed poll.

## Measured costs

The [benchmark](https://github.com/AndrewScibek/nomarch/blob/f0749c19a0534f3456684f4bfd1fa4601819b3d1/ui/scrape_bench_test.go) rotates ten in-memory HTTP
responses. The process CPU value changes every time. The tracked ID
count of the final pipeline either stays fixed, changes every fifth
read or changes every read. The latter path forces a full decode even
though the rest of the samples stay identical.

| Pipelines | Pipeline change | Before, µs | After, µs | Paired time | Bytes allocated | Faster pairs |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 2 | Never | 136.6 | 22.5 | −83.25% | −82.10% | 12/12 |
| 2 | Every fifth | 134.0 | 44.0 | −66.77% | −70.34% | 12/12 |
| 2 | Every read | 132.1 | 132.1 | −0.42% | −20.84% | 7/12 |
| 32 | Never | 1,434.5 | 26.0 | −98.23% | −98.31% | 12/12 |
| 32 | Every fifth | 1,475.1 | 294.6 | −80.55% | −82.35% | 12/12 |
| 32 | Every read | 1,461.1 | 1,412.6 | −2.91% | −18.05% | 8/12 |
| 128 | Never | 5,415.4 | 42.3 | −99.23% | −99.58% | 12/12 |
| 128 | Every fifth | 5,338.6 | 1,141.9 | −77.50% | −83.58% | 12/12 |
| 128 | Every read | 5,380.0 | 5,400.6 | +1.36% | −19.49% | 5/12 |

Times are medians for each build. Percentages are medians of changes
within the 12 pairs, so they can differ from the ratio of the two
rounded medians. For 128 pipelines changing every read, the median
time shift was −5.10% when the old build went first and +5.50% when
it went second. Treat busy-server timing as inconclusive. Allocated
bytes fell in all 108 pairs. Go reports the total bytes allocated per
read, which differs from the live heap and the process resident size.

The 216 timings cover 95,760 measured reads after warming both builds.
A read includes the health request, HTTP response handling, size checks,
parsing and verification of the pipeline count, last gauge and CPU.
Both builds read identical 6,335, 67,955 or 265,139 byte scrapes. The
transport supplies fixed bodies in memory. Network transfer, serving
Nomarch requests, inserting into history and drawing a chart are outside
the timer. A slow upstream can still dominate the time to the next update.

## Reproduce the comparison

Use Bash in `ui/`. The recorded run used Go 1.26.7 on Linux x86-64
with an Intel Core i7-14700F. Other workloads ran on separate CPUs.
Choose an available logical CPU. The script uses one Go scheduler
thread per test process and runs the same benchmark on both revisions.
Each revision goes first six times.

```bash
set -euo pipefail
cpu=16
dir=$(mktemp -d)
mkdir "$dir/before" "$dir/after"
git -C .. archive 41c32d1:ui | tar -x -C "$dir/before"
git -C .. archive f0749c1:ui | tar -x -C "$dir/after"
cp "$dir/after/scrape_bench_test.go" "$dir/before/"
for build in before after; do
  (cd "$dir/$build" && go test -trimpath -c -o "$dir/$build.test" .)
done
for pair in {1..12}; do
  order=(before after)
  if (( pair % 2 == 0 )); then order=(after before); fi
  for build in "${order[@]}"; do
    for size in 2 32 128; do
      case "$size" in
        2) runs=1200 ;;
        32) runs=100 ;;
        128) runs=30 ;;
      esac
      GOMAXPROCS=1 taskset -c "$cpu" nice -n 15 "$dir/$build.test" \
        -test.run='^$' -test.bench="^BenchmarkCollectorRead$/^${size}$" \
        -test.benchtime="${runs}x" -test.benchmem > "$dir/$pair-$build-$size.txt"
    done
  done
done
python3 -B docs/benchmarks/scrapes.py --collect "$dir" > "$dir/scrapes.csv"
python3 -B docs/benchmarks/scrapes.py "$dir/scrapes.csv"
```
