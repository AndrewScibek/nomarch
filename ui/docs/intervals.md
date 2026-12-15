# How the UI reuses a scrape

[Refresh costs](performance.md) · [Explain a gap](operations.md#explain-a-gap) · [Trial data](benchmarks/intervals.csv) · [Recalculate the tables](benchmarks/intervals.py)

At five-second intervals an hour of traffic contains 720 changes.
For eight pipelines, the UI server used to recheck 5,760 pairs of
readings on every refresh, including all their histogram buckets.
The collector can check each new pair once and share that work across
tabs. Each tab still chooses its own range and pipeline.

For a one-hour view in the eight-pipeline demo the **HTTP handler took
167 µs for a chart and 29 µs for a summary**, down from 430 and 294 µs.
The trade-off is about 0.30 µs of extra collector work per five-second
sample, even when nobody is looking at the dashboard.

## Why checking the middle matters

Suppose the counter for new IDs in `alpha` reads 100 at the start and
130 at the end. Subtracting those numbers gives 30. Now look at the
samples in between.

![Five samples of alpha and beta. A reset in alpha excludes one interval from their combined chart. The other intervals add 11, 121 and 11 IDs.](counter-reset.svg)

- **alpha** added 10 IDs before the reset and another 130 after it.
  The UI can account for 140 additions across 15 seconds.
- **beta** has four usable intervals. Selecting it alone shows all four
  new IDs in 20 seconds.
- **Both pipelines** have three usable intervals in common. The total
  is 143 new IDs in 15 seconds. The gap stays visible. Counting the one
  known addition during that gap would make the combined rate appear
  to fall even if `alpha` had been busy.

The [regression test](../intervals_test.go) uses those five readings.
A counter that decreases without a reported process restart still
needs investigation. Check the instance and target before attributing
the reset to a deployment.

## What happens at collection time

The [collector](../history.go) keeps the original readings. For each
adjacent pair it checks the pipeline names, histogram boundaries,
counter changes and bucket changes. A failed poll, process restart or
long delay marks an interval that all pipelines skip.

The [interval calculation](../intervals.go) stores four combined counts
for the chart and a flag for intake issues. A chart filtered to one
pipeline uses that pipeline's readings. On a refusal the UI goes back
to the affected samples for per-pipeline causes. A summary request
skips drawing the chart and building the bars.

For a run of compatible readings, adding the changes in a counter is
equivalent to subtracting the first reading from the last. The same
holds for each cumulative histogram bucket. The UI adds the bucket
changes across runs and calculates p95 once. Each shared gap starts a
fresh baseline. A name change, incompatible bucket or individual
counter reset sends the affected portion through the per-pipeline
calculation. Short fragments can go through it too. Elapsed times
are added in sample order so irregular scrape times produce the same
rates in both calculations.

## What changed per request

The [handler benchmark](../state_bench_test.go) compares `a71011b` with
`c48341b`. **Full** includes chart points, batch bars and any recorded
intake issues. **Summary** serves the pipeline tables, report list and
connection page. All times are microseconds per request.

| Requested range | Full, before → after | Paired change | Summary, before → after | Paired change |
| --- | ---: | ---: | ---: | ---: |
| 5 min | 57.1 → 36.5 | −37.5% | 42.1 → 19.8 | −53.0% |
| 15 min | 129.3 → 58.6 | −54.1% | 85.2 → 21.1 | −76.0% |
| 1 hr | 430.4 → 166.5 | −62.2% | 294.3 → 29.0 | −90.1% |
| 1 hr, `github-checks` | 383.5 → 161.6 | −57.3% | 242.6 → 27.4 | −88.7% |

The [interruption benchmark](../intervals_bench_test.go) starts from the
same hour. It inserts a failed poll, resets the new-ID counter on one
pipeline or adds an ID-limit refusal to every interval on each pipeline.

| One-hour workload | Full, before → after | Paired change | Summary, before → after | Paired change |
| --- | ---: | ---: | ---: | ---: |
| Failed poll | 437.8 → 166.7 | −61.6% | 291.7 → 28.9 | −89.9% |
| One counter reset | 438.9 → 189.7 | −58.1% | 282.4 → 47.7 | −84.0% |
| 5,760 extra refusals | 547.2 → 488.5 | −16.3% | 301.6 → 28.9 | −90.2% |

The last chart still builds the full attribution for all eight
pipelines and returns 94,278 bytes. The ordinary one-hour responses
stay at 70,988 and 6,072 bytes. For those requests the median allocated
bytes fell from 141,740 to 135,451 for full and from about 28,659 to
22,370 for summary. These measurements include the HTTP recorder's
copy of the response.

The tables show medians of 12 runs. Each percentage is the median of
the changes within the 12 pairs. The five-minute chart was faster in
11 pairs. The other 13 requests were faster in all 12. The median
improved with either build first in every request case.

## What changed per scrape

The collector benchmark feeds **722 already parsed readings** to a
new history. This covers the hour, a baseline and a retention margin.
It excludes the HTTP scrape and Prometheus decoding.

| Work for 722 readings | Before | After |
| --- | ---: | ---: |
| Time | 31.1 µs | 249.7 µs |
| Allocated bytes | 35,280 | 52,280 |
| Allocations | 12 | 734 |

Recording a sample increased from about 43 ns to 346 ns. Each reading
gets one extra small allocation. The collector runs once for all tabs.
Its extra cost can exceed the savings on a dashboard that nobody
opens. Allocation totals include slice growth while filling the hour.
They do not measure resident memory.

## Reproduce the comparison

Run `python3 -B docs/benchmarks/intervals.py` to recalculate the saved
results. The script checks the order of every pair, the 722-sample
collector workload and the response lengths for each request. For
correctness, the [tests](../intervals_test.go) compare whole views
against a replay that checks every interval separately, including
intake details, histogram results, rates and recent gaps.

To repeat the timings, run this Bash block at the `ui/` directory.
The original runs used Go 1.26.7 on Linux x86-64 with an Intel Core
i7-14700F. Other work ran on separate cores. Choose an available
logical CPU for `cpu`. The same test files run on both revisions.

```bash
set -euo pipefail
cpu=22
dir=$(mktemp -d)
mkdir "$dir/before" "$dir/after"
git -C .. archive a71011b | tar -x -C "$dir/before"
git -C .. archive c48341b | tar -x -C "$dir/after"
cp "$dir/after/intervals_bench_test.go" "$dir/before/"
for build in before after; do
  (cd "$dir/$build" && go test -c -o "$dir/$build.test" .)
done
for n in {1..12}; do
  order=(before after)
  if (( n % 2 == 0 )); then order=(after before); fi
  for build in "${order[@]}"; do
    taskset -c "$cpu" nice -n 14 "$dir/$build.test" -test.cpu=1 -test.run '^$' \
      -test.benchtime=400x -test.benchmem \
      -test.bench '^(BenchmarkDashboardViews|BenchmarkDashboardInterruptions|BenchmarkHistoryRecord)$' \
      > "$dir/$n-$build.txt"
  done
done
python3 -B docs/benchmarks/intervals.py --collect "$dir" > "$dir/intervals.csv"
python3 -B docs/benchmarks/intervals.py "$dir/intervals.csv"
echo "$dir"
```

The 360 timings cover 134,400 handler requests and 6,931,200 sample
insertions. They measure one caller, with request construction, routing,
history calculation, JSON encoding and an in-memory HTTP recorder.
Network transfer, separate log requests, the Nomarch server and browser
rendering are outside these handler timings.
