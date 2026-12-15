# What does each kind of log cost?

[Choose outputs for a pipeline](../../log-output.md) · [All measurements](trials.csv) · [Other studies](../README.md)

**If you need to find successful IDs, keep completion reports.** For 250,000
successful IDs sent in 100 tagged requests, disabling just metadata saved
19,009,300 bytes. Every completion still had a searchable line with the
UUID and service mask. Disabling both removed all 58,759,300 bytes of
per-ID and per-batch output for that burst. The summaries still counted
250,000 completions.

We also left 100,000 IDs waiting for service `b`. **Every setting kept
all 100,000 loss reports**, including which service was missing. A team
that uses the logs to investigate failed deliveries can keep those
reports without storing a second copy of every ID in the batch lines.

## What goes into stdout

Each column counts bytes from **one burst**. These are complete log lines
including their prefixes and newlines. They exclude startup messages,
periodic summaries and any work a separate log collector does.

| Output kept | `log_completions` | `log_metadata` | 250,000 successes | 100,000 losses |
| --- | --- | --- | ---: | ---: |
| Both, the default | true | true | 58,759,300 | 21,803,720 |
| Completions and losses | true | false | 39,750,000 | 18,000,000 |
| Tagged batches and losses | false | true | 19,009,300 | 21,803,720 |
| Losses only | false | false | 0 | 18,000,000 |

The sender added `{"tags":["job[1]","test"]}` under `meta` in every
request. For these pipeline and service names, each success line cost
159 bytes and each loss cost 180. Each tagged request added 93 bytes
plus 38 per UUID, even when the same UUID had already appeared at
another service. Changing names, tag contents or formatting changes
the totals. A tagged line can reveal a successful ID even when
`log_completions` is off.

## CPU and request rate

**Keeping only losses saved processor time in 59 of 60 pairs** against
the first default run and 60 of 60 against its repeat. The server still
parsed the requests, tracked each ID and expired it on schedule.
Its processor could skip formatting and writing the omitted lines.
The missing case had no successes to skip, so only the tagged lines
could account for a reduction in output bytes.

The table compares `losses` with `all` for identical HTTP bodies.
Percentages are paired changes. CPU is time per check-in. Brackets
show the middle half of the twelve changes in whole-process CPU.

| Case | Processor CPU | Whole-process CPU | Lower process CPU | Accepted per second |
| --- | ---: | ---: | ---: | ---: |
| Ordered | −54.80% | −33.43% [−38.10, −21.49] | 11/12 | −1.83% |
| Shuffled | −44.43% | −31.66% [−40.15, −24.78] | 12/12 | −1.67% |
| Medium | −52.39% | −20.19% [−29.92, −13.19] | 11/12 | +0.87% |
| Single | −48.76% | −16.64% [−25.18, −11.52] | 11/12 | +4.92% |
| Missing | −22.72% | −19.95% [−29.22, −14.16] | 11/12 | −0.06% |

Whole-process CPU includes the HTTP workers and work after the
response, through expiry. Processor CPU sums the two pipeline
threads. The acceptance rate covers only the client's time sending
requests and waiting for their replies. Its middle half crossed zero
in all five comparisons. **Plan around the log volume you save.**
These tests give little evidence of a consistent request-rate gain.

### Keeping one output

Whole-process CPU changes are relative to `all`. The last column
repeats the default run. Its payload and settings are identical
to the control, so the spread shows how much the timing can move on
this host.

| Case | Only completions and losses | Only tagged batches and losses | Repeat both outputs |
| --- | ---: | ---: | ---: |
| Ordered | −21.65% | −16.59% | −10.78% |
| Shuffled | −7.19% | −15.50% | +15.18% |
| Medium | −10.23% | −7.58% | +0.35% |
| Single | −14.37% | −4.30% | −1.05% |
| Missing | −16.27% | −9.96% | −0.29% |

The default repeat measured higher whole-process CPU in ten of
twelve shuffled pairs and lower CPU in ten of twelve ordered pairs.
Small differences between settings deserve caution. In particular,
disabling successful reports in the missing case removed zero bytes.
Its measured CPU change cannot be credited to fewer log lines.

### Leaving unused tags out of the request

With both outputs disabled, the sender could omit the tags too.
This saved exactly 34 request bytes per POST in this study. That
works out to just 3,400 bytes for the 500,000 observations in the
ordered case, compared with 17,408 bytes for 512 observations sent
one at a time. In every case the middle half of whole-process CPU
changes for `losses` to `omit` included zero. Senders with larger
metadata should measure their own payloads. The one-ID case did show
a 3.85% median rise in accepted check-ins per second in ten of twelve
pairs. No other batch size showed that clear a direction.

## What ran

One binary served every trial. Commit `558c297` includes the experimental
formatter that groups UUIDs when writing metadata. These figures isolate
output choices on that build. To compare the formatter itself, see the
[separate metadata experiment](../metadata/README.md).

| Case | IDs | IDs per POST | POSTs | Check-ins |
| --- | ---: | ---: | ---: | ---: |
| Ordered | 250,000 | 5,000 | 100 | 500,000 |
| Shuffled | 250,000 | 5,000 | 100 | 500,000 |
| Medium | 32,768 | 128 | 512 | 65,536 |
| Single | 256 | 1 | 512 | 512 |
| Missing | 100,000 | 2,500 | 40 | 100,000 |

All IDs went through required service `a`. Ordered, medium and single
sent each batch to `b` immediately after `a`. Shuffled sent every `a`
batch before replaying all IDs in a different order at `b`. Missing sent
nothing to `b`. Each process had one active pipeline and one idle pipeline.
The server used a two-second tracking window. A single loopback client
sent one request at a time over a persistent connection. Stdout went
to a temporary file.

The four rows in the output table correspond to `all`, `completions`,
`metadata` and `losses` in the CSV. Two extra runs help interpret them.
`repeat` repeats `all` with exactly the same settings and payloads.
`omit` uses the same settings as `losses` but leaves the `meta` field
out of every request. The runner checked the two settings through
`/metrics` before sending. It verified HTTP responses, expected UUIDs
and masks on emitted reports, the order and contents of metadata
lines, and counts in the processor summaries through expiry. When
both outputs are off, only the totals can confirm successes.

Twelve rounds rotated all six choices. Each choice occupied each
position twice. Each pair ran in both orders six times each. We
paired readings within a round and report the median of the twelve
percentage changes. The middle half uses inclusive quartiles.
The run covered 360 processes, 91,008 POSTs and 83,955,456 check-ins,
including 38,377,728 completed IDs and 7,200,000 losses.

## Reproduce

From the repository root, `python3 -B docs/benchmarks/log-output/summarize.py`
checks [the CSV](trials.csv) and prints all comparisons. To measure a
new set, use a Linux machine with `taskset` and readable `/proc` process
and thread counters. This run used Rust 1.100.1 and Python 3.12.14
on an i7-14700F under WSL2. Adjust the CPU lists for your host.
Allow about an hour for the built-in warmup and expiry waits.

```bash
set -euo pipefail
dir=$(mktemp -d)
mkdir "$dir/source" "$dir/rounds"
git archive 558c297 Cargo.toml Cargo.lock src | tar -x -C "$dir/source"
git show 2dfce6c:scripts/compare.py > "$dir/compare.py"
cp docs/benchmarks/log-output/{run,summarize}.py "$dir/"
(
  cd "$dir/source"
  cargo build --release --locked --target-dir "$dir/target"
)
cd "$dir"
cp target/release/nomarch .
for n in {1..12}; do
  taskset -c 12 nice -n 8 python3 -B run.py "$n" nomarch \
    --server-cpus 0,2,4,6 --runner compare.py > "rounds/$n.csv"
done
python3 -B summarize.py --collect rounds > trials.csv
python3 -B summarize.py
```

For the recorded run, each round was split at case boundaries using
`--case` in [the same seeded order](run.py). The collector checks the
order, the binary digest, output lengths and all workload parameters.
A source snapshot without these two commits can still check the
recorded readings with [summarize.py](summarize.py).
