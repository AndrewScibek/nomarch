# Reading a burst of loss reports

[Report retention](operations.md#report-retention) · [Benchmarks](../reports_bench_test.go) · [Raw trials](benchmarks/reports.csv)

Suppose an identity worker stops granting access during a signup import.
Ten thousand `tenant-onboarding` IDs expire together. You want recent
examples in **Loss reports** while the counters in **Overview** tell you
how many signups were affected.

In this test, reading 10,000 such loss lines took **1.46 ms**, down from
**21.24 ms**. The reader kept the same 500 reports and marked the history
as limited. Allocations fell from 16.18 MB to 2.63 MB per read. Keep
the original log if you need all 10,000 UUIDs.

Once the reports are in memory, [the refresh comparison](report-refresh.md)
shows what each open tab downloads as more signups expire.

## How the reader limits work

1. Read up to 2 MiB of new bytes into a buffer with room for any
   unfinished line from the previous poll.
2. Scan forward for line endings and record the byte offsets of possible
   losses. A successful check-in or ordinary metadata line needs no
   further processing.
3. Starting at the newest candidate, check the entire line, timestamp,
   UUID, mask and list of missing names. A malformed line sets the
   limited-history flag and leaves space for an older valid report.
   Once 500 valid rows are available, earlier rows cannot enter the list.
4. Restore file order and discard enough old rows to make room before
   appending. Readers get a separate snapshot, so the next write can
   reuse the list's storage.

The 500-row limit bounds **valid rows retained**. A file full of malformed
candidates can still require a validation attempt for every candidate.
The reader skips lines longer than 32 KiB.

## Results

Each read starts at offset zero with an empty list. Fixtures use the
onboarding service names and alternate the optional email bit on loss
lines. Every fixture fits within one read. The other lines are successful
completions.

| Lines | Losses | Before | After | Paired time change | Reads faster |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1 | 2.33 µs | 2.29 µs | −1.8% | 8/8 |
| 200 | 20 | 59.63 µs | 54.94 µs | −8.1% | 7/8 |
| 10,000 | 0 | 1.04 ms | 0.92 ms | −12.9% | 7/8 |
| 10,000 | 100 | 1.23 ms | 1.11 ms | −10.0% | 8/8 |
| 10,000 | 1,000 | 3.04 ms | 1.92 ms | −37.0% | 8/8 |
| 10,000 | 10,000 | 21.24 ms | 1.46 ms | −93.1% | 8/8 |

A separate test appends already decoded rows to a full list. It excludes
file access, decoding and readers. In this test, making room in the
existing slice removed the need to allocate memory for the append.

| New reports | Before | After | Allocated bytes per append, before → after |
| ---: | ---: | ---: | ---: |
| 1 | 5.23 µs | 0.22 µs | 40,960 → 0 |
| 20 | 12.46 µs | 0.16 µs | 114,687 → 0 |
| 500 | 16.73 µs | 0.89 µs | 147,455 → 0 |

Each time is the median of eight runs. The percentage is the median of
eight within-pair changes. The order alternated. The measurements use
Go 1.26.7 on Linux x86-64, an Intel Core i7-14700F and one pinned logical
CPU. Other work ran on separate cores. The file was already open and
read repeatedly, so these figures describe cached reads. They exclude
Nomarch's work, collector scheduling, HTTP requests and rendering.
Allocated bytes reflect temporary Go allocations. See the separate
[dashboard refresh measurements](performance.md) for HTTP handler costs.

## Check the retained UUIDs

A separate loopback test wrote 14,000 incomplete onboarding attempts to
a real Nomarch log, exceeding the 2 MiB read limit. The API returned
the newest 500 UUIDs in file order, newest first. All 500 masks and
missing names matched the original lines. The reader flagged limited
history. The next 73 losses displaced 73 older rows. A further 650
losses replaced the entire list. Successful attempts and metadata
stayed out of the response.

The [reader tests](../reports_test.go) also cover a partial final line,
oversized input, log rotation and malformed entries between valid rows.

## Reproduce the comparison

Use Bash and Go from `ui/`. Both builds use the same
benchmark file. `parent` is the last revision before the reader change.
The commands leave the results in a temporary directory.

```bash
set -e
work=$(mktemp -d)
mkdir "$work/parent" "$work/change"
git -C .. archive fb184db | tar -x -C "$work/parent"
git -C .. archive 3dbc9d4 | tar -x -C "$work/change"
cp "$work/change/reports_bench_test.go" "$work/parent/"
for name in parent change; do
  (cd "$work/$name" && go test -c -o "$work/$name.test")
done
for trial in {1..8}; do
  order=(parent change)
  if (( trial % 2 == 0 )); then order=(change parent); fi
  for name in "${order[@]}"; do
    "$work/$name.test" -test.run '^$' -test.cpu 1 -test.benchtime=300ms \
      -test.bench '^BenchmarkReport(Read|Retention)$' -test.benchmem \
      > "$work/$trial-$name.txt"
  done
done
echo "$work"
```

For CPU affinity on Linux, prefix both test executables with
`taskset -c N`, replacing `N` with an available logical CPU number.
Compare the two builds on the same host with similar background load.
