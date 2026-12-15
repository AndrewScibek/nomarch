# What happens when services miss different events?

[Performance](../../performance.md) · [Report writer](../../../src/processor/reports.rs) · [Workload generator](../../../scripts/compare.py)

The [follow-up measurements](follow-up/README.md) separate tracker CPU
from total process CPU and test sustained arrivals during expiry.

Consider a catalog revision sent to several workers. If search alone
falls behind, most reports list the same missing service. If each
worker stalls on different UUIDs, Nomarch has to produce many different
lists. Both incidents can produce exactly 100,000 loss reports.

In the second case, the revised writer used **33.5% less CPU per
check-in** in the median pair. A burst of identical loss reports used
**6.5% more**. The same executable run against itself varied by a
similar amount on identical losses. Check the controls before using
these results to size a deployment.

## Workloads

Each process received 100,000 distinct UUIDs. A check-in is one
observation of one UUID by one service. Every process wrote 100,000
individual event lines. All success logging was enabled.

| Workload | Check-ins | Different masks | Completions | Losses | Pattern |
| --- | ---: | ---: | ---: | ---: | --- |
| [Complete](complete.csv) | 200,000 | 1 | 100,000 | 0 | Every batch goes to A and then B. |
| [Missing](missing.csv) | 100,000 | 1 | 0 | 100,000 | Only A reports. B is always missing. |
| [Onboarding](onboarding.csv) | 250,000 | 2 | 0 | 100,000 | Every signup lacks `owner-access`. Half received a welcome email. |
| [Optional](optional.csv) | 500,079 | 256 | 0 | 100,000 | Eight optional workers vary. Every UUID lacks `commit`. |
| [Fan-out](fanout.csv) | 549,234 | 511 | 0 | 100,000 | After ingest, at least one of nine required workers is missing. All 511 incomplete combinations occur. |
| [Mixed](mixed.csv) | 570,079 | 512 | 70,000 | 30,000 | The optional workload, with a final `commit` check-in for 70% of IDs. |

The optional and mixed workloads report optional observations before
`commit`. A completion captures the mask when the last required service
checks in. Later optional check-ins cannot change the emitted line.

## Results

The columns headed **Control** and **Candidate** are separate medians
of server CPU nanoseconds per check-in. All changes are medians of
eight **paired** percentage changes. They can differ from the ratio
of the two medians. Brackets give the inclusive 25th and 75th
percentiles of the changes. Every run is included.

| Workload | Control | Candidate | CPU change [middle 50%] | Lower CPU | Accepted/s change | HTTP p95 change |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Complete | 118.04 | 126.39 | +11.9% [+1.3, +31.7] | 2/8 | −0.3% | +0.9% |
| Missing | 160.85 | 174.97 | +6.5% [−3.7, +21.6] | 3/8 | +0.1% | +10.8% |
| Onboarding | 109.46 | 102.54 | −8.1% [−18.1, +5.2] | 5/8 | +2.6% | −5.4% |
| Optional | 137.80 | 102.81 | −25.5% [−35.8, −14.9] | 7/8 | +4.4% | +2.7% |
| Fan-out | 160.43 | 107.57 | −33.5% [−38.6, −16.4] | 6/8 | +5.2% | −8.9% |
| Mixed | 128.60 | 122.19 | −13.9% [−17.1, −7.9] | 7/8 | −3.3% | +22.1% |

The new writer does less formatting when the masks change. Repeated
identical masks already fit in the original cache. The higher CPU cost
on uniform completions warrants a separate measurement if your workload
mostly consists of successes.

The CPU clock includes the wait through final expiry. The HTTP client
stops timing at the last response, before incomplete IDs expire. The
mixed workload illustrates why these differences matter. Server CPU
fell, but the client accepted fewer observations per second and p95
increased. Request latencies varied substantially. In the complete case
one pair saw p95 rise by 241%. These runs establish no general latency
benefit. The [column definitions](../README.md#reading-a-row) also
explain memory and write counters.

## Same-binary controls

Both names here point to the same control binary. Alternating the first
process limits bias from run order, but the two processes in each pair
still run at different times on a shared host.

| Workload | CPU change [middle 50%] | Lower CPU | Accepted/s change | HTTP p95 change |
| --- | ---: | ---: | ---: | ---: |
| [Onboarding](same-onboarding.csv) | −1.6% [−17.2, +15.0] | 4/8 | +5.1% | −6.2% |
| [Missing](same-missing.csv) | +6.0% [−5.0, +21.9] | 4/8 | −4.3% | +6.7% |

These controls describe variability in two workloads. They provide
neither a correction factor nor a confidence interval for the others.

## Reproduce

All 128 fresh processes together handled 40,310,272 check-ins and
12,800,000 IDs. The runner checks every HTTP status and body, the
expected UUIDs and masks, report counts, processor totals and clean
shutdown. For each of the four variable workloads it compares the
entire report after the UUID, including every missing name in service
order. It rejects missing or repeated IDs. A failed run stops the
comparison.

These trials used Linux x86-64 on WSL2, an Intel Core i7-14700F,
Rust 1.100.1, Python 3.12.14, one active and one idle pipeline, and a
sequential loopback client. Each burst begins 100 ms into a wall-clock
second, after startup suppression. Requests contain at most 5,000 IDs.
The deadline is two seconds. The client waits 4.5 seconds after the
last response before checking the log, allowing for the next expiry tick.

Use a full clone, Bash, a Rust toolchain, Python 3.10+ and Linux `/proc`.
The control uses the server source at `2d9fbc8`. The candidate uses the
report writer from `3d61a63`. The commands below use the current HEAD as
the candidate. To repeat the measured comparison later, run them from
the revision containing this experiment. Both source trees come from
local Git objects. Adjust the CPU numbers for your machine.

```bash
set -euo pipefail
work=$(mktemp -d)
echo "Results directory $work"
for name in control candidate
do
  revision=2d9fbc8
  if [[ $name == candidate ]]
  then
    revision=HEAD
  fi
  mkdir "$work/$name-src"
  git archive "$revision" Cargo.toml Cargo.lock src | tar -x -C "$work/$name-src"
  cargo build --release --locked --manifest-path "$work/$name-src/Cargo.toml" \
    --target-dir "$work/$name-src/target"
  cp "$work/$name-src/target/release/nomarch" "$work/$name"
done
ln -s control "$work/same"
cp scripts/compare.py "$work/"
cp docs/benchmarks/reporting/summarize.py "$work/"
(
  cd "$work"
  for label in onboarding optional missing fanout mixed complete same-onboarding same-missing
  do
    second=candidate
    if [[ $label == same-* ]]
    then
      second=same
    fi
    taskset -c 12 python3 -B compare.py --mode "${label#same-}" \
      --server-cpus 0,2,4,6 --batch 5000 --events 100000 \
      --trials 8 --window 2 --align control "$second" > "$label.csv"
  done
  python3 -B summarize.py
)
```

To check the stored results without building or running Nomarch, run
`python3 -B docs/benchmarks/reporting/summarize.py`. The
[summary script](summarize.py) checks the trial order, pair sizes,
shutdown results and per-column medians before calculating the changes.
For each pair it divides the second value by the control value,
subtracts one and multiplies by 100.
