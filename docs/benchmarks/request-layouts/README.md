# Does JSON formatting change the cost of a check-in?

[How validation works](../../design.md#from-http-to-the-processor) · [Runner](../../../scripts/compare.py) · [Recalculate the tables](summarize.py)

Clients can keep their usual JSON encoder. For batches of 5,000 UUIDs
printed with indentation, the new decoder used **11% less server CPU per
check-in** and accepted **13% more check-ins per second** in this test.
Compact JSON already had a direct decoding path. Its results varied too
much to claim a speedup.

## What changed

Nomarch used to recognize a narrow arrangement of UUIDs and delimiters.
Line breaks or a second array in `meta` could send an entire batch through
the general JSON decoder. The [new path](../../../src/request.rs) looks
for the event list from the inside edges of two 512-byte regions. It asks
Serde to check the surrounding document and confirm which array belongs to
`events`. The UUID loop can then skip JSON whitespace between tokens.

If the check fails, Nomarch parses the original body with Serde. That
preserves the same validation rules, including the error position for a
bad UUID near the end. The whole request must pass before any check-in
reaches the processor. [Decoder tests](../../../src/request.rs) exercise
confusing brackets and malformed delimiters. [HTTP tests](../../../src/api_tests.rs)
check that a bad final ID leaves the queue empty.

## Measurements

Each link opens the 16 process readings and two summary rows for one
layout. Percentages are medians of eight paired changes. Lower CPU and
p95 are better. Higher acceptance rates are better.

| JSON sent to both builds | CPU per check-in | Pairs with lower CPU | Accepted check-ins/s | HTTP p95 | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Two-space indentation](pretty.csv) | −11.03% | 7/8 | +12.82% | −8.77% | −1.49% |
| [Compact](compact.csv) | −9.58% | 5/8 | +2.42% | +5.03% | +0.58% |
| [Compact, metadata last](meta-last.csv) | −17.17% | 7/8 | +10.84% | −9.05% | +2.77% |
| [Space after each comma and colon](spaced.csv) | −8.87% | 5/8 | +3.48% | −8.62% | +1.23% |
| [Compact, metadata first](meta-first.csv) | −7.09% | 5/8 | +8.18% | +7.11% | +0.98% |
| [Same binary twice, compact](same-compact.csv) | −2.97% | 4/8 | −2.42% | +6.51% | +1.52% |

The clearest patterns were indentation and metadata last. CPU fell in
both run orders for each. With metadata last, peak RSS rose in seven
pairs and memory after expiry rose by a median 4.56%. With metadata
first, the direction of the acceptance-rate change depended on which
build ran first. Keep field order out of client tuning decisions.

For compact JSON, median CPU went up 1.35% when the control ran first
and down 9.58% when it ran second. The percentages above come from the
pairs, so dividing the two independent medians in a CSV can give a
different result. The [summary](summarize.py) prints the middle half of
the paired changes and the two run orders separately.

### Limits of this comparison

- The last block ran the control against itself through a symlink. Even
  then, p95 rose in seven pairs. The control's median CPU was 144.09 ns
  per check-in in the compact comparison and 108.90 ns in the later
  same-binary block. Conditions changed on this shared host. A single
  baseline cannot correct the other blocks.
- Each process served only 40 timed requests, so p95 is its 38th fastest
  response. The numbers say little about sustained or concurrent load.
- Nonempty metadata makes the processor log all UUIDs and the metadata
  once per POST, alongside the completion reports. This extra work counts
  toward CPU. Compare the two builds **within the same row**. These runs
  cannot isolate how many CPU cycles the parser saved.
- The [original upstream comparison](../../performance.md) used different
  revisions, batches and timing. Keep its percentages separate.

## Workload and checks

Each of the 96 fresh processes received the same 100,000 distinct UUIDs.
A single loopback client posted each group of 5,000 to service `a`, then
to `b`, on the same connection. A second pipeline stayed idle. The two
metadata layouts used `{"tags":["job[1]","test"]}`, including brackets
inside a string. Bodies were serialized before measurement.

The runner checked all 3,840 POST responses, each completed ID and
service mask, and the per-pipeline totals through expiry. Together the
runs covered 19.2 million check-ins and 9.6 million completions. No run
reported a shutdown error.

Acceptance rate spans the first POST through the last HTTP reply. The
process CPU clock covers all server threads from just before the first
POST through another 4.5 seconds after the last reply, including reporting
and expiry. Startup, shutdown and the client's log verification are
outside that clock. The server used its default success logging, with
stdout going to a temporary file. Bursts were free to start at any point
in a wall-clock second.

## Reproduce on Linux

Use a checkout containing `939dd2f` and `5255ef5`. Both builds use the
locked release profile with thin LTO. The recorded runs used Rust 1.100.1,
Python 3.12.14 and an Intel Core i7-14700F on Linux x86-64. Adjust the
CPU numbers to fit your machine. The script writes new readings to a
temporary directory. It takes about 15 minutes after compilation.

```bash
set -euo pipefail
work=$(mktemp -d)
for build in control candidate; do
  rev=939dd2f
  if [[ $build == candidate ]]; then rev=5255ef5; fi
  mkdir "$work/$build-src"
  git archive "$rev" Cargo.toml Cargo.lock src | tar -x -C "$work/$build-src"
  (cd "$work/$build-src" && CARGO_TARGET_DIR="$work/target" cargo build --release --locked)
  cp "$work/target/release/nomarch" "$work/$build"
done
git show 5255ef5:scripts/compare.py > "$work/compare.py"
cp docs/benchmarks/request-layouts/summarize.py "$work/"
cd "$work"
ln -s control same
for name in pretty compact meta-last spaced meta-first same-compact; do
  other=candidate
  layout=$name
  if [[ $name == same-compact ]]; then other=same; layout=compact; fi
  taskset -c 12 nice -n 8 python3 compare.py --mode complete --layout "$layout" \
    --server-cpus 0,2,4,6 --batch 5000 --events 100000 --window 2 --trials 8 \
    control "$other" > "$name.csv"
done
python3 summarize.py
echo "$work"
```
