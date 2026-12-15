# How much does it cost to serve a scrape?

[Monitor Nomarch](../../operations.md#metrics) · [Dashboard collector](../../../ui/docs/collector.md) · [HTTP trials](http.csv) · [Rendering trials](render.csv)

With 32 quiet pipelines a `GET /metrics` took **74 µs of server CPU**,
down from **297 µs**. Median client wait fell from 816 to 571 µs on
loopback. The response still carried every pipeline and process sample.

At one scrape every five seconds, the measured paired saving of 222 µs
would add up to about **0.16 CPU seconds per hour** for that one reader.
This is an extrapolation from back-to-back requests. Choose your scrape
interval for the [gaps you need to see](../../../ui/docs/operations.md#explain-a-gap).
The savings matter more with many pipelines or frequent scrapes.

## What happens when only one value changes?

Suppose a deployment pipeline hits its ID limit. The very next scrape
must expose the extra refusal, even if the signup and webhook pipelines
have been idle all day. Nomarch can reuse the encoded signup and webhook
samples while writing a new count for the deployment pipeline.

```mermaid
flowchart TD
    A["GET /metrics reads queue depths"] --> S{"Pipeline sample"}
    S -->|Unchanged| R["Reuse encoded text"]
    S -->|Changed counter or gauge| V["Write the new value"]
    S -->|First read or changed histogram| E["Run the text encoder"]
    R --> B["Combine all samples in label order"]
    V --> B
    E --> B
    B --> H["Add fresh Linux process data and send the response"]
```

- [The exporter](https://github.com/AndrewScibek/nomarch/blob/f2d6c9de407796f6e912d2c770c764e2694abb67/src/metrics.rs)
  reads queue depths on every request. Processors publish batch histograms,
  event counters and tracked IDs roughly once a second. Refusals update
  immediately. Polling faster does not force an early processor tick.
- [The renderer](https://github.com/AndrewScibek/nomarch/blob/f2d6c9de407796f6e912d2c770c764e2694abb67/src/metrics/cache.rs)
  compares scalar values in the same floating-point representation used
  by Prometheus. Histogram observations only accumulate. A changed count
  causes the encoder to refresh the buckets, total and sum together.
  There is no expiry timer on a cached row.
- Scrapes share a lock while they sample queues and prepare pipeline
  text. Event handlers and processors keep running. Nomarch retains up
  to 1 MiB of encoded pipeline text per server. Labels, metric handles,
  temporary buffers and HTTP responses use additional memory. A response
  bigger than the cache limit still goes out in full.
- This optimization and the [UI collector's reuse](../../../ui/docs/collector.md)
  are independent. The dashboard still downloads the body and checks its
  contents. A Prometheus server can benefit without a dashboard.

## Loopback HTTP results

Each row compares twelve pairs of fresh processes. The control was
[`38eb321`](https://github.com/AndrewScibek/nomarch/commit/38eb321ac59caacaf7bd6467b9a4ee9e7195e84d)
and the candidate was
[`f2d6c9d`](https://github.com/AndrewScibek/nomarch/commit/f2d6c9de407796f6e912d2c770c764e2694abb67).
Both [clean builds](builds.txt) matched the measured executables byte
for byte. The candidate used less CPU in all 108 pairs.

| Pipelines | ID refusal before | CPU before, µs | CPU after, µs | CPU change | Client p95 change | Final RSS change, KiB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 2 | None | 73.06 | 53.16 | −27.57% | +0.52% | −76 |
| 2 | Every fifth GET | 78.81 | 54.42 | −31.66% | −8.13% | −10 |
| 2 | Every GET | 80.58 | 58.91 | −26.49% | −0.37% | −34 |
| 32 | None | 297.28 | 74.24 | −74.65% | −22.32% | −168 |
| 32 | Every fifth GET | 300.99 | 75.99 | −75.02% | −30.00% | −96 |
| 32 | Every GET | 300.67 | 75.04 | −74.91% | −30.75% | −166 |
| 128 | None | 1,039.09 | 141.03 | −86.20% | −40.99% | −178 |
| 128 | Every fifth GET | 1,043.35 | 140.47 | −86.76% | −30.83% | +138 |
| 128 | Every GET | 1,077.00 | 143.14 | −86.82% | −40.40% | +178 |

Before and after are separate medians. Changes are medians of the
differences or percentages calculated **within each pair**. The two
methods can give slightly different numbers.

The two-pipeline p95 was lower in only six of twelve quiet pairs and
six of twelve pairs with a refusal every time. Memory also varied.
With 128 pipelines and a refusal every fifth scrape, resident memory
after warmup rose by a paired median of 272 KiB. Treat CPU savings
and memory use as separate questions.

### What the timer includes

The [client](run.py) used one persistent connection per process and
rotated test order. Each build ran first six times in each workload.
A fresh process served one initial reading, ten warmup readings, then
400, 160 or 80 measured GETs at 2, 32 or 128 pipelines respectively.
The study counted **46,080 measured GETs** and **18,432 forced refusals**.

Each refusal sent two distinct IDs to the last pipeline, which allowed
only one live ID. The runner required HTTP 503 with the ID-limit error and
`Retry-After: 1`. It checked the exact pipeline block on every GET and
required Linux CPU time to advance. Only the expected counter could
change. The [CSV](http.csv) records the first and last pipeline digests.

- `get_cpu_us` uses the Linux process CPU clock across all server threads
  immediately around each GET. `total_cpu_us` covers the entire measured
  sequence including time spent handling the intervening POSTs. Both
  divide CPU time by the number of measured GETs.
- `p50_us` and `p95_us` use client elapsed time from sending a GET to
  finishing its body. The latter uses the nearest rank within each trial.
  `body_bytes` excludes HTTP headers. `warm_KiB` and `end_KiB` are
  resident memory readings from `smaps_rollup` after warmup and at the end.
- These were consecutive loopback requests on one host. Scheduling,
  network latency, competing readers and admitted traffic can change the
  result. The forced refusals model a counter that changes immediately.
  The next test isolates changes to many counters and buckets.

## When processing times change too

The [rendering test](render.rs) compared the renderer to a full
`Registry::gather` and `TextEncoder` in the same executable. It changed
a rotating set of pipelines between pairs, updating event counts,
tracked IDs and the processing histogram. Every pair emitted identical
bytes. These measurements exclude HTTP, process statistics and the
work that produced the metrics.

| Pipelines | Pipelines updated per pair | Full encoder, µs | Reuse, µs | Thread CPU change |
| ---: | ---: | ---: | ---: | ---: |
| 2 | 1 | 18.05 | 4.97 | −72.39% |
| 2 | 2 | 18.13 | 7.91 | −56.44% |
| 32 | 1 | 249.05 | 11.68 | −95.31% |
| 32 | 16 | 284.11 | 64.64 | −77.16% |
| 32 | 32 | 263.53 | 117.00 | −56.54% |
| 128 | 1 | 891.10 | 27.93 | −96.84% |
| 128 | 64 | 938.05 | 221.04 | −75.96% |
| 128 | 128 | 930.45 | 365.16 | −60.76% |

The [raw data](render.csv) covers 41,376 timed pairs in eight rounds
per combination. Each method ran first in half the pairs. Times are
thread CPU nanoseconds per round, divided by the iteration count and
1,000 for the table. The table uses `one`, `half` and `each`. With two
pipelines, `half` repeats the one-pipeline pattern. The CSV also includes
`quiet`, `rejected` and `all`. That last stress case additionally changes
the suppression and rejection counters on every pipeline.

## Reproduce the measurements

Recalculate the saved trials with Python 3.10 or newer from the repository root.

```sh
study=docs/benchmarks/server-scrapes
python3 -B -m unittest discover -s "$study"
python3 -B "$study/summarize.py"
```

For fresh runs, use a [full clone](../README.md#rebuild-a-recorded-revision),
Linux with access to the child process's `smaps_rollup`, a stable Rust
toolchain, `sha256sum` and `taskset`. This run used Rust 1.100.1,
Python 3.12.14 and an Intel Core i7-14700F under WSL2. Pick logical CPUs
available on your host. The two servers use separate builds and bind
only to temporary loopback ports.

```sh
set -eu
study=docs/benchmarks/server-scrapes
out=$(mktemp -d)
sh "$study/build.sh" "$out/bin"
taskset -c 12 nice -n 14 python3 -B "$study/run.py" "$out/bin" \
  --server-cpus 0,2,4,6 > "$out/http.csv"
taskset -c 14 nice -n 14 sh "$study/render.sh" > "$out/render.csv"
python3 -B "$study/summarize.py" --builds "$out/bin/builds.txt" \
  --http "$out/http.csv" --render "$out/render.csv"
```

[The build script](build.sh) uses pinned Git snapshots.
[The rendering script](render.sh) adds the comparison test to a disposable
copy of the candidate. Neither changes your checkout. Executable hashes
may differ on other build hosts. Pass your own build manifest when
summarizing a new run.
