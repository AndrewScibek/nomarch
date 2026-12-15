# What does a dashboard refresh cost?

[Quick start](../README.md) · [Time ranges](operations.md#reading-a-time-range) · [Raw runs](benchmarks/history.csv) · [Reading loss reports](report-reader.md)

A refresh reads a snapshot that the collector already holds. In the
eight-pipeline demo, the one-hour `GET /api/state` handler took about
**0.50 ms** per request after the history changes. The previous version
took **0.68 ms**. Each request allocated about 51 KB fewer bytes.

## Where the time went

1. Find the first sample in the selected range. Copy references back
   one extra sample so the first change in a counter can be calculated.
   A five-minute view used to copy the whole hour.
2. Reserve space for the known number of pipelines and chart points.
   The slices can fill without growing and copying their contents.
3. Keep each pipeline's endpoint for the next comparison. If a pipeline
   disappears, its missing sample breaks both adjacent intervals.
4. Accumulate histogram changes while checking the counters. If any
   selected pipeline has a gap, discard that interval's combined totals.
   A healthy pipeline still keeps its individual measurements.

The collector still polls at the configured interval. Browser tabs use
the same readings and can request different pipelines or time ranges.

## Results

The [benchmarks](../history_bench_test.go) use one hour of demo history
sampled every five seconds. The first table covers the HTTP handler,
including routing, history, JSON encoding and an in-memory response
recorder. Network transfer, browser rendering and upstream scrapes
are outside the measurement.

| Selection | Before | After | Paired time change | Allocated bytes per request, before → after |
| --- | ---: | ---: | ---: | ---: |
| 5 min, all | 77.8 µs | 60.6 µs | −20.8% | 54,229 → 38,475 |
| 15 min, all | 186.0 µs | 142.1 µs | −23.0% | 91,625 → 65,886 |
| 1 hr, all | 678.8 µs | 498.8 µs | −25.8% | 261,097 → 210,524 |
| 1 hr, `github-checks` | 607.4 µs | 451.6 µs | −24.5% | 244,792 → 194,218 |

Isolating the history calculation shows why shorter time ranges save
more memory. These allocations are temporary. They do not measure the
size of the collector's retained history or the process's resident memory.

| Selection | Before | After | Paired time change | Allocated bytes per calculation, before → after |
| --- | ---: | ---: | ---: | ---: |
| 5 min, all | 48.5 µs | 32.1 µs | −33.2% | 22,400 → 6,648 |
| 15 min, all | 129.4 µs | 91.1 µs | −31.2% | 40,832 → 15,096 |
| 1 hr, all | 494.0 µs | 348.6 µs | −29.7% | 106,368 → 55,800 |
| 1 hr, `github-checks` | 435.4 µs | 305.2 µs | −30.6% | 106,368 → 55,800 |

Before and after are medians from eight pairs. The percentage is the
median of the eight within-pair changes. This can differ from dividing
the displayed medians. The run order alternated. Every measured case
took less time with the change in all eight pairs.

## Run the comparison

Use Bash in this checkout. The commands build both test executables
in a temporary directory and use the same benchmark file for both.
`parent` is `7013b11` and `change` is the checkout under test.

```bash
set -e
work=$(mktemp -d)
mkdir "$work/parent" "$work/change"
git archive 7013b11 | tar -x -C "$work/parent"
git archive HEAD | tar -x -C "$work/change"
cp "$work/change/history_bench_test.go" "$work/parent/"
for name in parent change; do
  (cd "$work/$name" && go test -c -o "$work/$name.test")
done
for trial in {1..8}; do
  order=(parent change)
  if (( trial % 2 == 0 )); then order=(change parent); fi
  for name in "${order[@]}"; do
    "$work/$name.test" -test.run '^$' -test.cpu 1 -test.benchtime=300ms \
      -test.bench 'Benchmark(History|DashboardState)' -test.benchmem \
      > "$work/$trial-$name.txt"
  done
done
echo "$work"
```

The recorded runs used Go 1.26.7 on Linux x86-64, an Intel Core
i7-14700F and one pinned logical CPU. To pin both binaries on Linux,
put `taskset -c N` before `"$work/$name.test"` in the trial loop with
an available CPU number in place of `N`. Absolute times depend on the
machine, Go version and other activity. Use the paired results to
compare builds on the same machine.
