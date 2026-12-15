# Which workloads use less CPU?

[Server performance](../../performance.md) · [Raw trials](trials.csv) · [Builds](builds.txt) · [Recalculate](summarize.py)

For **ordered batches with two short tags**, the candidate used **18.6%
less server CPU per check-in** than the published build. With a
different combination of downstream workers missing for each ID, the
reduction was **18.0%**. With **mixed outcomes** it was **22.9%**.
All three comparisons held up against a second run of the published
binary. Plain ordered completions and single-ID requests showed little
consistent change.

The choice of baseline matters. The much larger [savings against the
archived ancestor](#against-the-archived-ancestor) include improvements
already present in the published server. Start with the comparison
below if you already run the server from the first combined repository.

## Against the published build

![Median server CPU change and middle 50% across twelve rounds. Tagged batches, a fan-out to nine downstream workers and mixed outcomes show consistent reductions. Ordered completions without tags vary around zero.](cpu.svg)

A check-in is one observation of a UUID by one service. Reading the UUID
at two services counts twice. The figure shows the middle half of the
12 paired CPU changes in each workload. Green lines stay below zero
across that middle half. The intervals describe variation in these runs.
They do not give a confidence level for future traffic.

| Workload | CPU ns/check-in, published → candidate | CPU change | Check-ins/s | HTTP p95 | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordered completions | 137.3 → 144.1 | +1.5% | −4.5% | +7.3% | +3.3% |
| Shuffled completions | 201.2 → 172.5 | −12.0% | +6.5% | −13.0% | +2.2% |
| One missing worker | 199.1 → 181.8 | −8.0% | +7.3% | −9.0% | +1.8% |
| 128 IDs per POST | 476.6 → 446.2 | −2.2% | −1.7% | +9.1% | +4.2% |
| One ID per POST | 44,803.1 → 45,016.4 | +1.3% | +0.5% | +2.5% | +2.9% |
| Indented JSON | 162.4 → 145.5 | −11.3% | +0.8% | −1.0% | +3.0% |
| Tagged batches | 214.1 → 153.1 | −18.6% | +17.6% | −24.1% | +2.7% |
| Tagged and shuffled | 260.1 → 248.7 | −13.0% | +6.1% | −5.4% | +1.4% |
| Signup without access | 128.5 → 129.8 | +0.3% | −2.8% | +31.4% | +5.3% |
| Nine downstream workers | 166.4 → 138.6 | −18.0% | −0.4% | −7.9% | +1.1% |
| Mixed outcomes | 167.2 → 135.6 | −22.9% | +10.6% | +0.6% | +3.8% |

The times are separate medians for each build. Each percentage is the
median of the changes within matching rounds, so the percentage can
differ from a ratio of the two medians. Higher check-ins/s means the
client received acknowledgments faster. Lower CPU, p95 and RSS are better.

**Memory increased.** Median paired peak resident memory rose 1.1–5.3%
across these workloads. For mixed outcomes the median readings were
8.94 and 9.38 MiB and the candidate used more in all 12 pairs. The
[capacity guide](../../capacity.md) explains what to watch on a
longer-lived instance.

**Timing varied.** On the signup workload HTTP p95 rose 31.4% relative
to the published build and fell 1.5% relative to its identical repeat.
CPU changed +18.2% when the published build ran first and −12.2% in
the opposite order. Treat the signup result as inconclusive. Ordered
tagged batches used less CPU in 12 of 12 pairs against the published
build and 11 of 12 against its repeat. The paired change against the
repeat was −17.1%.

### How much came from report formatting?

The `settings` and `candidate` builds differ only in the report writer
among the Rust sources. For the nine-worker workload, CPU on the two
processor threads fell **39.0%**. For mixed outcomes it fell **33.3%**.
All 12 pairs improved in each case. Process-wide CPU fell 18.4% and
18.7% respectively. HTTP acceptance changed −1.5% and −0.7%. Most
of the work of printing the missing workers happens at expiry, after
the client already has its response.

A fixed missing worker gives the writer the same text to print on
every line. That workload used 2.7% more process CPU at the paired
median, with four of twelve pairs lower. See the [expiry-only
measurements](../reporting/follow-up/README.md) for a closer look at
the cost of different service masks.

## Against the archived ancestor

| Workload | CPU ns/check-in, ancestor → candidate | CPU change | Check-ins/s | HTTP p95 | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordered completions | 693.6 → 144.1 | −80.5% | +46.3% | −18.8% | −44.9% |
| Shuffled completions | 701.1 → 172.5 | −75.0% | +56.1% | −25.2% | −49.6% |
| One missing worker | 1,080.4 → 181.8 | −82.8% | +53.6% | −27.8% | −47.6% |
| 128 IDs per POST | 1,042.7 → 446.2 | −59.4% | +15.3% | −7.9% | −30.7% |
| One ID per POST | 49,765.9 → 45,016.4 | −10.4% | +5.7% | −5.0% | +5.4% |
| Indented JSON | 720.4 → 145.5 | −79.7% | +39.0% | −21.6% | −45.0% |

The candidate used less process CPU in every pair for all five batched
workloads. For single-ID traffic that held in 11 of 12 pairs, while
peak RSS was higher in every pair. The tiny trial sends only 512
check-ins. Idle CPU over the drain contributes more per check-in here
than it does in a burst of 200,000.

The [original study](../../performance.md#small-requests) saw a drop
in single-ID throughput. In this run throughput improved in seven
pairs out of twelve with a median change of +5.7%. The two studies used different builds and schedules.
For small requests, measure your own traffic before expecting a
throughput gain.

## Checks and limitations

The 528 processes handled **96,912 POSTs** and **121,697,328 check-ins**.
The verifier accounted for 28,945,152 completion reports and
15,840,000 losses. The archived build reported a disconnected processor
channel after SIGTERM in **55 of its 72 trials**. The measurement window
had closed and all expected expiries were present in the logs. No other build wrote a shutdown
diagnostic. The original per-process logs were temporary. Each CSV row
stores the expected counts for a verified trial and a shutdown flag.

## What ran

The [manifest](builds.txt) pins four source revisions and the SHA-256
of each release binary. All were built from this repository's existing
Git objects. A second clean build reproduced each hash.

| Label | Revision | Reason for including it |
| --- | --- | --- |
| `ancestor` | `9d4a6b0` | Archived implementation. The build script changes the listener only in a disposable copy so the test can use loopback. |
| `published` | `939dd2f` | The server sources and Cargo files in the first combined checkout, `41c32d1`, are identical to this build. |
| `settings` | `fe3f0ef` | Adds the JSON layout changes, logging controls and settings metrics to the published server. |
| `candidate` | `edb7d3b` | Same server as `settings` apart from the [report writer](../../../src/processor/reports.rs). |
| `repeat` | `939dd2f` | Another run of the exact published executable to show variation on an unchanged build. |

The three recent builds use default logging. The [discarded-tag
decoder](../tag-validation/README.md) came later and has a separate
experiment. Keep these results tied to their revisions.

Each case had 12 rounds of four fresh processes. For the first six
workloads the fourth build was `ancestor`. It lacks the tagged batch
logs and named missing-service reports required by the last five,
so those rounds used `repeat`. Each build occupied each position
three times. Each ordered pair of neighboring builds occurred three
times. For any comparison, each build ran first in six of the pairs.

| Case | Distinct IDs | Max IDs / POST | POSTs | Check-ins | What arrived |
| --- | ---: | ---: | ---: | ---: | --- |
| `ordered` | 100,000 | 2,500 | 80 | 200,000 | Each batch at A followed by the same IDs at B |
| `shuffled` | 100,000 | 2,500 | 80 | 200,000 | All of A, then B in a different order |
| `missing` | 100,000 | 2,500 | 40 | 100,000 | Only A. Every ID expires incomplete |
| `medium` | 32,768 | 128 | 512 | 65,536 | Ordered completions in smaller batches |
| `single` | 256 | 1 | 512 | 512 | One check-in per HTTP call |
| `pretty` | 100,000 | 2,500 | 80 | 200,000 | Ordered completions with indented JSON |
| `tagged` | 100,000 | 2,500 | 80 | 200,000 | Ordered completions plus two short tags per batch |
| `tagged-shuffle` | 100,000 | 2,500 | 80 | 200,000 | Shuffled completions with the same tags |
| `onboarding` | 100,000 | 2,500 | 100 | 250,000 | Owner access missing, half received a welcome email |
| `fanout` | 100,000 | 2,500 | 223 | 549,234 | Intake and a different subset of nine downstream workers, always missing at least one |
| `mixed` | 100,000 | 2,500 | 232 | 570,079 | Intake, eight optional workers and a final commit for 70% of IDs |

### Verification and timing

Each process ran one active and one idle pipeline on four logical CPUs.
Both had a two-second tracking window and no explicit ID limit. A
separate client used one persistent HTTP connection on loopback after
startup suppression ended. The [runner](run.py) checked the executable
digests at startup and the tested binary again after each trial.
It fingerprinted the ordered bodies with their lengths. Every POST had to return `200 {}`.

The [verifier](../../../scripts/compare.py) required every expected UUID
exactly once with its outcome and mask. For current builds it checked
names of missing services, tagged lists in send order and the per-pipeline
summary totals. Only new and expired IDs were comparable in the older
summary format. Reports outside the measured interval failed the trial.

- **Server CPU** covers all threads. **Tracker CPU** sums the two
  processor threads using Linux `schedstat`. Both cover alignment, the
  submission burst and a 4.5-second wait after the last response to
  catch expiry work. The two times overlap. Never add them together.
- **Accepted check-ins/s** counts observations divided by the time from
  the first POST through the final response. **HTTP p95** is the
  nearest-rank 95th percentile of round trips within a trial. They
  exclude the expiry wait. A successful response on these uncapped
  pipelines means the server queued the batch.
- **Peak resident memory** uses Linux process high-water marks and
  endpoint readings. This can include startup. The [field guide](../README.md#reading-a-row)
  also explains the write counts and drained memory.
- The server process CPU clock starts before the client aligns the
  burst to 100 ms into a wall-clock second. This reduces the chance
  of crossing an integer-second boundary on the archived build.
  [Why alignment matters](../../performance.md#why-the-verifier-checks-ids).
  A short workload can be sensitive to idle background work.
- Host activity, scheduling and frequency scaling can affect timings.
  The machine ran other jobs on separate logical CPUs. This workload
  measures one sequential client. It does not establish a production
  throughput limit.

## Reproduce the comparison

Run these commands from the repository root with Python 3.10 or newer.
The first two recalculate the saved results and check the diagram with
no server or Git history. The tests also rebuild all eleven request
sequences in memory and compare their fingerprints with every saved row.

```sh
study=docs/benchmarks/integrated
python3 -B "$study/summarize.py"
python3 -B "$study/paired.py" | cmp - "$study/cpu.svg"
python3 -B -m unittest discover -s "$study"
```

The tests and fresh runs use the exact `scripts/compare.py` from
`edb7d3b`. They check its SHA-256 digest before loading it. If the
working copy differs, they read the recorded file from local Git
history without switching branches or downloading anything.
[Restore a missing revision](../README.md#rebuild-a-recorded-revision)
if needed. Use `--runner PATH` only when deliberately testing a
different copy of the verifier.

For a fresh run use Bash, Linux with per-thread `schedstat` and
`taskset`, a complete Git checkout and a stable Rust toolchain.
The recording used Rust 1.100.1, Python 3.12.14 and an Intel Core
i7-14700F. Choose available logical CPUs for the server and client.
The full schedule takes roughly 90 minutes here, plus build time.
The sample commands save the earlier server's shutdown diagnostics
separately from the CSVs.

```bash
set -euo pipefail
study=docs/benchmarks/integrated
dir=$(mktemp -d)
git show c1fab4817bb7d2f62320dde566a90fe68d7dedad:scripts/build-comparison.sh > "$dir/build.sh"
sh "$dir/build.sh" "$dir/bin" --integrated
mkdir "$dir/rounds"
for n in {1..12}; do
  taskset -c 12 nice -n 8 python3 -B "$study/run.py" "$n" "$dir/bin" \
    --server-cpus 0,2,4,6 > "$dir/rounds/$n.csv" 2> "$dir/rounds/$n.log"
done
python3 -B "$study/summarize.py" --builds "$dir/bin/builds.txt" \
  --collect "$dir/rounds" > "$dir/trials.csv"
python3 -B "$study/summarize.py" --builds "$dir/bin/builds.txt" \
  --data "$dir/trials.csv"
```

Review the `.log` files before using new timings. The runner allows
diagnostics after termination only on the archived binary. For a quick
sanity check, add `--case fanout` to a single round and keep that
four-row file separate. The summary expects all 528 rows.
