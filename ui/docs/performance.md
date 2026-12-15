# What does a dashboard refresh cost?

[Quick start](../README.md) · [Local endpoints](operations.md#local-endpoints) · [Process trials](benchmarks/process.csv) · [History trials](benchmarks/intervals.csv) · [Reading loss reports](report-reader.md)

[Reading a scrape](collector.md) and serving a browser tab are two
different costs. One collector polls Nomarch even with no open tabs.
The [history comparison](intervals.md) measures how much
work the collector can share across browser tabs. In the eight-pipeline
demo, one-hour requests took **167 µs with charts** and **29 µs for
summaries**. The collector spent about 0.30 µs more per sample.
See [how a reset affects two pipelines](intervals.md#why-checking-the-middle-matters)
and [how to repeat the measurements](intervals.md#reproduce-the-comparison).

## Loss reports

A tab displaying 500 retained signup losses used to download the same
list at every refresh. A quiet refresh now transfers just the current
state. With one new loss each time, total JSON per refresh fell from
89,560 to 6,247 bytes. Replacing all 500 reports still requires a full
download. See [the update diagram and six paired workloads](report-refresh.md).

## Batch processing times

The [Time breakdown](operations.md#count-batches-over-a-processing-time)
on **Pipelines** uses the counts already summed for p95. Opening the
dialog or changing the threshold sends no request. The page adds
`timings=1` to each refresh so the total and every band come from
the same reading.

| 1-hour request, eight demo pipelines | Without counts | With counts | Extra JSON |
| --- | ---: | ---: | ---: |
| Pipelines list, summary | 6,072 B | 6,225 B | 153 B |
| `github-checks` details, full charts | 64,801 B | 64,935 B | 134 B |

These sizes include nine finite demo boundaries. A live histogram can
have a different number of buckets. To check your build, run the
following in `ui/` and compare `bodyB/op`, the uncompressed response
size. `B/op` measures allocations in the Go test process.

```sh
go test -run '^$' -bench '^BenchmarkBatchTimings$' -benchtime 400x -benchmem
```

## The Connection page

[CPU and memory history](operations.md#compare-cpu-and-memory) adds one
array with at most 31 entries to the summary. In the eight-pipeline demo
an hour of charts added **4,167 bytes** to the response. The collector
kept the same five-second schedule. A dashboard tab made one local
request per refresh.

| Range | Summary bytes | Process bytes | Full bytes | Summary µs | Process µs | Full µs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 5 min | 5,945 | 9,868 | 13,079 | 22.4 | 31.6 | 38.8 |
| 15 min | 6,059 | 10,089 | 23,706 | 23.4 | 34.9 | 67.7 |
| 1 hour | 6,072 | 10,239 | 70,988 | 31.2 | 48.2 | 197.1 |

The three requests return different information. Summary has the
latest process values. Process adds average CPU and the highest resident
memory sample for each time bar. Full includes the event charts used by
Overview. The one-hour process response added one allocation per call
over the summary in the median run. That includes the HTTP recorder.
The benchmark excludes scrapes, browser work and network transfer.

The [108 timings](benchmarks/process.csv) cover 64,800 handler calls on
revision `38eb321`. Each cell is a median from 12 runs. The six view
orders ran twice each, with the ranges in a fixed order. The machine
also ran other tests. Compare the views within this run. With the same
test history, byte counts are easier to reproduce than elapsed times.

To check the saved results from `ui/`, run
`python3 -B docs/benchmarks/process.py`. To repeat the test, use Bash
with a free CPU on Linux. This run used Go 1.26.7 and an Intel Core
i7-14700F.

```bash
set -euo pipefail
cpu=18
dir=$(mktemp -d)
export GOMAXPROCS=1
go test -c -trimpath -o "$dir/ui.test" .
n=0
for cycle in 1 2; do
  for triple in "summary process full" "process full summary" "full summary process" \
                "full process summary" "process summary full" "summary full process"; do
    n=$((n+1))
    for view in $triple; do
      taskset -c "$cpu" nice -n 14 "$dir/ui.test" -test.run='^$' \
        -test.bench="^BenchmarkConnection$/$view$" -test.benchtime=600x -test.count=1 \
        > "$dir/$n-$view.log"
    done
  done
done
cp docs/benchmarks/process.py "$dir/"
python3 -B "$dir/process.py" --collect "$dir" > "$dir/process.csv"
python3 -B "$dir/process.py"
```

## Pages that need charts and pages that only need totals

This earlier comparison measured the introduction of the summary
response. The [original results](benchmarks/views.csv) predate the
shared interval calculations.

The one-hour **Loss reports** page used to request 720 chart points
every five seconds in the eight-pipeline demo. It needs the counts,
the available time range and the pipeline names. The list of missing
IDs comes from a separate endpoint.

At the time of this measurement, Loss reports, the Pipelines list and
Connection used `GET /api/state?range=1h&view=summary` for that range.
The state response
fell from **70,987 to 6,072 bytes**, a 91% reduction. Overview and the
details for a selected pipeline still request the full chart history.

Both views benefit from three changes.

- Pass counters and histograms by reference while calculating deltas.
- Check each sample's histogram boundaries once. A mismatch breaks
  both adjacent intervals. Healthy pipelines keep their individual
  measurements even when the combined chart has a gap.
- Send the JSON encoder's buffer directly to the HTTP response. This
  saves a second copy. The encoder adds one trailing newline.

The summary view also skips building chart points, grouping batch
sizes and attributing refusals to time bars. Its `points` array is
empty. Its counts, rates, gaps, processing percentiles and log status
match the full view. The [equivalence test](../state_test.go) checks
the fields after successful, missed and recovered scrapes.

### Results for a single refresh

| Requested view | Handler time, before → after | Paired time change | Bytes allocated, before → after | JSON bytes, before → after |
| --- | ---: | ---: | ---: | ---: |
| Full, 5 min | 66.1 → 58.7 µs | −13.2% | 42,636 → 29,090 | 13,078 → 13,079 |
| Summary, 5 min | 64.6 → 42.4 µs | −37.7% | 42,684 → 17,138 | 13,078 → 5,945 |
| Full, 15 min | 150.8 → 129.7 µs | −14.9% | 73,503 → 48,948 | 23,705 → 23,706 |
| Summary, 15 min | 149.8 → 86.4 µs | −42.5% | 73,551 → 19,202 | 23,705 → 6,059 |
| Full, 1 hr | 523.4 → 432.4 µs | −17.0% | 215,196 → 141,484 | 70,987 → 70,988 |
| Summary, 1 hr | 522.2 → 280.5 µs | −46.5% | 215,244 → 28,403 | 70,987 → 6,072 |
| Full, 1 hr, `github-checks` | 467.6 → 381.8 µs | −18.1% | 195,082 → 129,564 | 64,800 → 64,801 |
| Summary, 1 hr, `github-checks` | 463.6 → 248.8 µs | −46.5% | 195,146 → 28,498 | 64,800 → 6,052 |

The [handler benchmark](../state_bench_test.go) replayed each query
against `4fc217c` and `1e57339`. The older handler ignored `view=summary`
and always returned charts. Each row compares the same request on both
builds. The summary measurements include both the shared improvements
and the smaller response. Each number is a median of 12 runs. Percentage
changes are medians of the 12 within-pair changes.

The five-minute full view ran faster in ten pairs. The other seven
cases ran faster in all twelve. Both orders had the same direction of
change. The test measures a single caller, including request construction,
routing, history, encoding and an in-memory HTTP recorder. The temporary
allocations include the recorder's copy of the response. They say little
about retained collector memory. Browser rendering, network transfer,
separate report requests and upstream scrapes are outside the timer.

### Reproduce the view comparison

[Recalculate the results](benchmarks/views.py) with
`python3 -B docs/benchmarks/views.py`. To repeat the timings, run this
Bash block in `ui/`. It builds both test executables, copies
the same benchmark into the older checkout and keeps the output in a
temporary directory. The original run used Go 1.26.7, a Linux x86-64
host with an Intel Core i7-14700F and one pinned logical CPU. Other work
ran on separate cores. Set `cpu` to an available CPU on your machine.

```bash
set -euo pipefail
cpu=22
dir=$(mktemp -d)
mkdir "$dir/before" "$dir/after"
git -C .. archive 4fc217c | tar -x -C "$dir/before"
git -C .. archive 1e57339 | tar -x -C "$dir/after"
cp "$dir/after/state_bench_test.go" "$dir/before/"
for name in before after; do
  (cd "$dir/$name" && go test -c -o "$dir/$name.test" .)
done
for n in {1..12}; do
  order=(before after)
  if (( n % 2 == 0 )); then order=(after before); fi
  for side in "${order[@]}"; do
    taskset -c "$cpu" nice -n 14 "$dir/$side.test" -test.run '^$' -test.cpu=1 \
      -test.benchtime=400x -test.bench '^BenchmarkDashboardViews$' -test.benchmem \
      > "$dir/$n-$side.txt"
  done
done
python3 -B docs/benchmarks/views.py --collect "$dir" > "$dir/views.csv"
python3 -B docs/benchmarks/views.py "$dir/views.csv"
echo "$dir"
```

## Earlier history changes

[Original readings](benchmarks/history.csv) · [Time ranges](operations.md#reading-a-time-range)

The earlier comparison used `7013b11` and `995aa80`. These builds
predate the batch-size chart and the summary response.

A refresh reads a snapshot that the collector already holds. In the
eight-pipeline demo, the one-hour `GET /api/state` handler took about
**0.50 ms** per request after the history changes. The previous version
took **0.68 ms**. Each request allocated about 51 KB fewer bytes.

### Where the time went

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

### Results

The [original benchmarks](https://github.com/AndrewScibek/nomarch/blob/995aa809a639d0c06a9a858f01b8688b4d525720/history_bench_test.go) use one hour of demo history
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

### Run the comparison

Use Bash in `ui/`. The commands build both test executables
in a temporary directory and use the same benchmark file for both.
`parent` is `7013b11` and `change` is `995aa80`.

```bash
set -e
work=$(mktemp -d)
mkdir "$work/parent" "$work/change"
git -C .. archive 7013b11 | tar -x -C "$work/parent"
git -C .. archive 995aa80 | tar -x -C "$work/change"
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
