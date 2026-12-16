# The cost of logging request metadata

[What the API accepts](../../operations.md#http-api) · [Request layouts](../request-layouts/README.md) · [Logger runs](formatter.csv) · [HTTP runs](http.csv) · [Follow-up](recheck.csv) · [Recalculate](summarize.py)

A sender can submit 5,000 UUIDs with one tag on the request. With
metadata logging enabled, Nomarch writes the tag and the entire list of
IDs on one line. That line was **190,093 bytes** in this test, before
any completion reports. Grouping the UUIDs while formatting cut logger
CPU by 52% at that size. It left the number of bytes unchanged.

The effect on the server depended on the workload. In the first HTTP
comparison, ordered batches of 5,000 IDs used 16% less process CPU.
Shuffled batches of the same size used 13% more. The two cases also put
metadata in different positions. A [repeat with matched sizes](#follow-up-with-equal-batch-sizes)
did not reproduce the increase in process CPU. Small requests and
out-of-order traffic still warrant a separate check.

## What changed

The grouped formatter is an experiment at `26b9e25`. Inspect its source
with `git show 26b9e25:src/processor/reports.rs`. The combined server
keeps the original formatting path pending stronger evidence on
untagged traffic.

The [experiment](formatter.rs) uses the standard
UUID debug representation for lists of one to three IDs. For longer
lists it formats up to 64 UUIDs at a time in a 2,432-byte scratch buffer.
The logger receives each group as one string. It still writes a single
record for the whole batch. A group boundary preserves the separator,
the UUID order and any duplicates.

If a downstream consumer never uses a tag, omitting `meta` avoids
sending it, decoding it and logging the ID list. Turning off completion
logs alone still leaves the batch metadata on stdout. Keep secrets and
customer data out of tags.

## Isolated logger cost

The [Linux test](formatter.rs) ran both formatters inside one process
through the same `env_logger` instance. A counting writer accepted the
bytes in memory. These times include the timestamp, logger and tag text.
They exclude HTTP, tracking and writes to a log file.

| IDs per batch | Standard, CPU ns per ID | Grouped, CPU ns per ID | Paired change | Lower in |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 287.33 | 288.30 | −0.47% | 7/12 |
| 3 | 110.26 | 109.93 | −0.03% | 6/12 |
| 4 | 87.90 | 85.10 | −3.38% | 12/12 |
| 16 | 38.62 | 28.35 | −26.71% | 12/12 |
| 64 | 25.44 | 14.44 | −42.93% | 12/12 |
| 128 | 23.19 | 12.17 | −47.37% | 12/12 |
| 5,000 | 20.71 | 10.07 | −51.51% | 12/12 |
| 13,000 | 20.78 | 9.97 | −51.69% | 12/12 |

The full [288 readings](formatter.csv) cover 12 sizes, 5,309,904 timed
batches and 130,557,696 UUIDs. Each pair checked the text of the ID list
before timing, warmed both paths and compared emitted byte counts. Sizes
rotated between rounds and the first formatter alternated. Timings for
the tiny lists varied around zero. At every tested size of four or more,
the grouped path used less CPU in every pair.

## HTTP comparison

The [runner](run.py) compared release builds `dee6786` and `26b9e25`.
Each round shuffled the six cases, then ran both binaries back to back
in each case. Odd rounds began with the control and even rounds began
with the candidate. The same-binary case ran the control twice through
two filenames. The table reports the median change within 12 pairs.
Compare builds horizontally within one workload.

| Case | IDs per POST | Distinct IDs | Metadata | Processor CPU | Process CPU | Accepted check-ins/s | HTTP p95 |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| `bulk` | 5,000 | 250,000 | Last | −14.15% | −16.09% | +4.38% | −16.31% |
| `shuffled` | 5,000 | 250,000 | First | +15.03% | +13.48% | −1.20% | +5.58% |
| `medium` | 128 | 32,768 | First | −11.18% | −2.20% | −0.35% | −2.16% |
| `single` | 1 | 256 | Last | +3.34% | +4.93% | +1.05% | −0.42% |
| `plain` | 5,000 | 250,000 | None | +4.52% | −3.47% | +3.63% | +0.25% |
| `same` | 5,000 | 250,000 | Last | +1.64% | −2.15% | −2.81% | +1.51% |

Only `shuffled` sent all batches to service A before posting a shuffled
copy to B. The others alternated A and B with the same IDs in each
pair of requests. The tag was `{"tags":["job[1]","test"]}`. The
[verifier](../../../scripts/compare.py) checked HTTP responses, every
ordered list of IDs with its metadata, every completion with its service
mask, and the pipeline totals through expiry.

Across 144 fresh processes the runner verified 34,176 POSTs, 31,776
metadata records, 49,585,152 check-ins and 24,792,576 completions. It
kept the measurements and discarded the temporary logs after checking
each process.

### Reading the results

- **Ordered traffic.** The two processor threads used less CPU in 11
  pairs and the whole process used less in ten. The middle half of the
  process CPU changes ranged from −26.66% to −1.71%.
- **Shuffled traffic.** Process CPU rose in ten pairs. The median rose
  15.27% when the control ran first and 10.88% when it ran second.
  Rounds 5 and 12 had especially large increases. All rounds are included.
- **Other cases.** The middle half of the process CPU changes spanned
  zero for every other case. The same-binary check also showed wide
  variation in request timing. An idle RSS difference was already present
  before some runs sent their first batch. These results do not establish
  a general improvement in throughput, request latency or memory use.

## Follow-up with equal batch sizes

The [second set of 144 processes](recheck.csv) held the workload at
250,000 distinct IDs and 5,000 IDs per request. This added 14,400 POSTs,
12,000 batch metadata lines, 72 million check-ins and 36 million
completions. The same release executables, input UUIDs, logging,
processor sampling and ordering protocol applied. The single-CPU case
restricted the server to CPU 6, which can also change the number of HTTP
workers. The other cases used CPUs 0, 2, 4 and 6.

| Arrival order and layout | Processor CPU | Process CPU | Middle half of process CPU changes | Accepted check-ins/s | HTTP p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordered, metadata first | −18.80% | −8.95% | −22.39% to +0.99% | +1.99% | −1.34% |
| Shuffled, metadata first | −3.80% | −5.57% | −12.42% to +1.23% | −4.69% | +9.54% |
| Shuffled, metadata last | −7.45% | −6.42% | −12.47% to +1.32% | +1.78% | −4.32% |
| Shuffled, no metadata | +10.21% | +3.10% | −7.33% to +10.54% | −5.73% | +11.71% |
| Shuffled, metadata first, one CPU | −5.48% | −4.13% | −11.07% to +4.50% | +1.98% | −10.29% |
| Shuffled, metadata first, same binary | +1.04% | +1.70% | −0.93% to +4.63% | +1.81% | −1.75% |

The shuffled, metadata-first repeat changed direction on process CPU.
The original increase of 13.48% became a decrease of 5.57%, with eight
of twelve repeats below zero. The middle half of process CPU changes
spanned zero in all six follow-up cases. These runs do not establish a
consistent process CPU penalty or saving for that traffic.

The first binary alternated within each case. The six cases themselves
were shuffled, so some occupied a particular position more often than
others. There was a one-minute pause between follow-up rounds three
and four. The identical-binary control used tagged traffic. It cannot
tell us the variation on the untagged path by itself.

Two findings affect the decision to use this change.

- The isolated formatter results held up best in ordered traffic.
  Processor CPU fell in 11 of 12 ordered pairs with metadata first and
  in 11 of 12 with metadata last in the original run.
- With shuffled traffic **and no tags**, the grouped formatter never
  ran. Even so, the new binary accepted fewer check-ins per second in
  11 of 12 pairs. This makes the full-binary comparisons hard to
  attribute to formatting alone. Check ordinary traffic and HTTP
  latency on your own deployment before relying on a throughput gain.

## What each clock measures

A client made one request at a time on a loopback connection. The HTTP
timer stopped at the last successful reply. The uncapped server can
acknowledge a batch while earlier batches are still waiting for the
processor. The p95 is the nearest-rank percentile of 100 requests in
each large run or 512 in the medium and single-ID runs.

Server CPU includes the active burst and another 4.5 seconds after the
final HTTP reply for processing, reporting and expiry. The process clock
includes every server thread. The separate processor measurement sums
the first field of Linux `schedstat` for the active and idle pipeline
threads, sampled immediately before and after the process readings.
Its denominator is the same number of check-ins. The runner checks that
exactly two nonleader threads inherit the executable name and their IDs
remain stable. This convention depends on how this version names threads.

The [summary](summarize.py) shows the median for each build, the median
of the twelve percentage changes, inclusive quartiles, the number of
lower readings and both run orders. Dividing the two build medians can
give a different percentage. The shared host ran other work on separate
cores, so timing is specific to these runs.

## Reproduce on Linux

The original environment used Rust 1.100.1, Python 3.12.14 and an Intel
Core i7-14700F. Adjust the CPU numbers to fit your machine. From the
Nomarch repository, run `python3 -B docs/benchmarks/metadata/summarize.py`
to read the stored data. The following Bash commands build the releases
in separate directories and write fresh readings outside the checkout.

```bash
set -euo pipefail
dir=$(mktemp -d)
bench="$PWD/docs/benchmarks/metadata"
for name in control candidate; do
  rev=dee6786
  if [[ $name == candidate ]]; then rev=26b9e25; fi
  mkdir "$dir/$name-src"
  git archive "$rev" Cargo.toml Cargo.lock src | tar -x -C "$dir/$name-src"
  (cd "$dir/$name-src" && CARGO_TARGET_DIR="$dir/$name-target" cargo build --release --locked)
  cp "$dir/$name-target/release/nomarch" "$dir/$name"
done
git show 26b9e25:scripts/compare.py > "$dir/compare.py"
mkdir -p "$dir/candidate-src/src/bin" "$dir/rounds" "$dir/recheck"
cp "$bench/formatter.rs" "$dir/candidate-src/src/bin/"
(cd "$dir/candidate-src" && CARGO_TARGET_DIR="$dir/candidate-target" cargo build --release --locked --bin formatter)
cp "$bench/"{run.py,summarize.py} "$dir/"
cd "$dir"
taskset -c 22 nice -n 12 candidate-target/release/formatter > formatter.csv
ln -s control same
for i in {1..12}; do
  taskset -c 12 nice -n 8 python3 -B run.py "$i" --server-cpus 0,2,4,6 \
    --runner compare.py > "rounds/$i.csv"
done
python3 -B summarize.py --collect rounds > http.csv
for i in {1..12}; do
  taskset -c 12 nice -n 8 python3 -B run.py "$i" --recheck --one-cpu 6 \
    --server-cpus 0,2,4,6 --runner compare.py > "recheck/$i.csv"
done
python3 -B summarize.py --collect recheck > recheck.csv
python3 -B summarize.py
echo "$dir"
```
