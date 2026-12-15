# The cost of validating unused tags

[Choose what to log](../../log-output.md) · [Profiles](trials.csv) · [HTTP trials](native.csv) · [Build manifest](builds.txt)

A worker may send a CI job ID, a branch and many test names in
`meta`. If the receiver discards all those tags, it still has to check
the JSON. A client that can omit the field saves the entire transfer.
For an existing client that always sends tags, the receiver can avoid
building a map just to throw it away.

For a request with **1,200 keys**, the new decoder cut
[server CPU per POST](#does-it-also-save-cpu-over-http) by **57–58%**.
In separate profiles it allocated **81% fewer bytes** and ran **70%
fewer instructions** across the lifetime of the process. One short tag
saved about 3% of the allocation calls with no consistent instruction
advantage. See [what was counted](#what-the-profiles-include) before
using these numbers for sizing.

## Which requests benefit?

The [control](https://github.com/AndrewScibek/nomarch/blob/edb7d3b5b34985706052c9715bd3d8d4ec944448/src/request.rs)
builds a map of owned strings and lists. It drops the map before queueing
when `log_metadata` is false. The [candidate](https://github.com/AndrewScibek/nomarch/blob/f8304132eab58453b684eb7960d602c1d1451436/src/request/metadata.rs)
selects the decoder when it loads the pipeline configuration.

| Setting on this server | What happens to an incoming tag |
| --- | --- |
| All pipelines disable metadata logging | Check every key, list and string while reading the JSON. Keep no tag map. |
| Some pipelines enable it | Build the map for all requests. Drop it before enqueueing on a pipeline that disables logging. |
| All pipelines enable it | Build the map and pass nonempty metadata to the processor. |

The parser must accept field orders where `meta` precedes `pipeline`.
The server can decide in advance to discard tags only if every route
allows it. In the mixed test, the receiver disabled metadata on active
pipeline `p` and enabled it on idle pipeline `q`. Sending the same
8,192 values to `p` then changed instruction count by just +0.21%.
That check helps distinguish the decoder change from simply turning off
the log writer. Individual completion logging was disabled in both builds
for every policy.

A valid map looks like `{"suite":["nightly","unit"]}`. A number in a
list, a bare string in place of the list or a malformed escape must
still produce an invalid request. The [decoder tests](https://github.com/AndrewScibek/nomarch/blob/f8304132eab58453b684eb7960d602c1d1451436/src/request.rs)
compare decoded fields and error locations with the ordinary parser.
Even an ignored field counts toward the 512 KiB request limit.

## What the profiles include

The [runner](measure.py) started two pipelines with one required service,
a 600-second window and room for 100,000 IDs each. Only `p` received
traffic. Each fresh process answered a health probe, took 16 POSTs on
one persistent loopback connection and published counters. The runner
waited 1.28 seconds after the last POST, read `/metrics` and stopped
the process before the window expired. It checked each response, active
and idle logging settings, admission and completion counts, the empty
queue, rejection counters and the number of batch lines.

The table covers the **all-off** policy. Each cell is the median of
six paired changes, with each executable first three times. All five
larger tagged cases from `medium` through `long` fell on all three
measures in every pair.

| Body | IDs / POST | Bytes / POST | Heap calls | Allocated bytes | Instructions |
| --- | ---: | ---: | ---: | ---: | ---: |
| No `meta` | 1 | 80 | 0.00% | +0.01% | −0.96% |
| Empty map | 1 | 90 | −0.04% | −0.02% | −2.72% |
| Two short values | 1 | 116 | −3.31% | −1.03% | +0.09% |
| `medium` · 128 values | 1 | 1,248 | −48.02% | −18.16% | −17.96% |
| `many` · 8,192 values | 1 | 73,824 | −98.17% | −68.99% | −58.82% |
| `escaped` · 8,192 escaped values | 1 | 139,360 | −98.13% | −54.41% | −41.49% |
| `wide` · 1,200 keys | 1 | 24,179 | −96.10% | −80.76% | −70.38% |
| `long` · one 96 KiB string | 1 | 98,403 | −3.79% | −30.16% | −14.79% |
| UUID batch without tags | 128 | 5,033 | +0.13% | +0.09% | −0.15% |
| UUID batch with two short values | 128 | 5,069 | −3.25% | −0.65% | −1.68% |

Memcheck counted allocation calls including reallocations and the sum
of requested bytes across the process lifetime. Those totals cannot
predict peak memory. Cachegrind counted executed user-space instructions.
Both include startup, request handling, tracking, the metrics read and
shutdown. Each tool ran its own processes. The experiment did not time
the profiled servers or run a leak analysis.

Across all three policies the [raw rows](trials.csv) cover **480
processes, 7,680 POSTs and 300,288 UUID observations**. The two logging
controls repeat five inputs each. The [summary](summarize.py) prints
the raw medians, range of paired changes and number of lower readings.
A workload with many short strings exposes per-string allocations more
clearly than a single long value occupying a similar number of bytes.

## Does it also save CPU over HTTP?

Yes for large collections of strings when **every pipeline discards
metadata**. The same server with a single short tag showed little change.
The [native run](native.csv) used the same binaries as the profiles,
with no profiler attached. Each round started three fresh processes for
a given input, one candidate and two copies of the control. The order
cycled through all six permutations twice.

For the 1,200-key input, the candidate spent **130 µs of server CPU per
POST** at the median. The two controls took **346 µs** and **328 µs**.
The candidate used less CPU than both controls in every round for the
three large collections below.

| Input | CPU / POST vs control | CPU / POST vs repeat | POST/s vs control | POST/s vs repeat | p95 vs control | p95 vs repeat |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Two short values | −1.8% | +0.3% | +0.9% | +3.3% | −2.2% | −0.5% |
| 128 values | −5.8% | −12.1% | −2.0% | +5.8% | +7.3% | −0.5% |
| 8,192 values | −49.7% | −47.5% | +29.3% | +27.0% | −23.1% | −17.6% |
| 8,192 escaped values | −27.4% | −34.3% | +14.4% | +21.7% | −10.2% | −19.5% |
| 1,200 keys | −57.9% | −56.6% | +38.8% | +43.5% | −31.4% | −34.1% |
| One 96 KiB string | −6.1% | −16.9% | +4.0% | +7.7% | +0.7% | −8.9% |

Each percentage is the median of the 12 within-round changes. Lower CPU
and p95 are better. Higher POST/s is better. Timing varied even with
identical binaries. For requests without tags, the repeat control handled
11.7% more POSTs per second at the paired median. For the long string
the candidate used less CPU in only eight of twelve rounds against
each control. The [full results](native_summary.py) also show ranges
and pair counts for the cases omitted from the table.

A useful control is `mixed` with 8,192 values. In that configuration
one idle pipeline still needs tags. CPU per POST moved −0.7% and +1.8%
relative to the controls. For the same input with logging enabled on
both pipelines the changes were +1.9% and −5.4%. These readings give
little reason to expect a gain in either configuration. With logging
on and no tags, CPU went up 1.8% and 3.3% at the paired median.
For `mixed` with 8,192 values, throughput fell 1.6% and 1.9%. Both
improvements and regressions occurred in each of those comparisons.

### How to read the native trials

The [HTTP runner](native.py) measured **720 processes, 877,824 POSTs
and 18,434,304 check-ins**. All accepted request bodies together
occupied 4,809,528,576 bytes. Enabled pipelines emitted 111,744 tagged
batch lines totaling 314,745,984 bytes. The verifier compared their
UUIDs, order and tags with the sent bodies and checked completion
totals and the absence of individual event reports. The CSV retains
the counts and byte totals. The per-process logs were temporary.

- Each process received 2,400 small POSTs, 640 batches of 128 UUIDs,
  or 256 of the larger requests. The `on` case with 8,192 values
  used 64 requests to stay within the queue capacity even while
  printing each batch. Compare builds within one policy and input.
- The server process CPU clock covered all threads from the first POST
  through a 1.28-second drain. Startup, the health probe, the final
  scrape and shutdown were outside that interval.
- The client timed one request at a time on a persistent loopback
  connection. The submission timer ended with the last response. Each
  p95 is the nearest-rank percentile of that process's round trips.
  These times include client overhead. The test does not measure
  saturation with concurrent senders or the delay until a completion
  is visible. Each pipeline had a 100,000-ID limit, so the server
  waited for the processor to admit each batch before responding.
- The recording used an Intel Core i7-14700F. The client ran on a
  separate logical CPU from the two assigned to the server. Other
  jobs ran on the machine.

## Reproduce the profiles

Run Bash from the repository root with a full Git history. The recorded
builds used Rust 1.100.1 on Linux x86-64, Python 3.12.14 and Valgrind
3.27.1. Use two logical CPUs available on the machine. A new toolchain
can change the hashes. Keep the regenerated manifest with the new rows
and compare only the matching builds.

```bash
set -euo pipefail
dir=$(mktemp -d)
mkdir "$dir/runs"
for build in control candidate; do
  revision=edb7d3b5b34985706052c9715bd3d8d4ec944448
  if [[ $build == candidate ]]; then
    revision=f8304132eab58453b684eb7960d602c1d1451436
  fi
  src="$dir/src-$build"
  mkdir "$src"
  git archive "$revision" Cargo.toml Cargo.lock src | tar -xf - -C "$src"
  cargo build --release --locked --manifest-path "$src/Cargo.toml" --target-dir "$src/target"
  cp "$src/target/release/nomarch" "$dir/$build"
  hash=$(sha256sum < "$dir/$build")
  printf '%s %s %s\n' "$build" "$revision" "${hash%% *}" >> "$dir/builds.txt"
done
cp docs/benchmarks/tag-validation/{measure,summarize}.py "$dir/"
(
  cd "$dir"
  for n in {1..6}; do
    for tool in memcheck cachegrind; do
      taskset -c 22 nice -n 16 python3 -B measure.py "$n" "$tool" . --cpu 18 \
        > "runs/$tool-$n.csv"
    done
  done
  python3 -B summarize.py --collect runs > trials.csv
  python3 -B summarize.py
)
```

## Reproduce the HTTP measurements

Use the temporary directory and `builds.txt` from the build loop above.
You can skip the Valgrind loop. Choose two available CPUs for the
server and a different CPU for the client. These commands run in the
same Bash shell from the repository root.

```bash
cp docs/benchmarks/tag-validation/{measure,native,native_summary}.py "$dir/"
(
  cd "$dir"
  mkdir rounds
  for n in {1..12}; do
    taskset -c 14 nice -n 14 python3 -B native.py "$n" . --cpus 8,10 \
      > "rounds/$n.csv"
  done
  python3 -B native_summary.py --collect rounds > native.csv
  python3 -B native_summary.py
)
```

To check the committed data without building or starting a server,
use Python 3.10 or later.

```sh
cd docs/benchmarks/tag-validation
python3 -B summarize.py
python3 -B native_summary.py
python3 -B -m unittest -q
```
