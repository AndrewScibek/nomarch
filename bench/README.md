# Nomarch Bench

Run the Goose workload against a disposable Nomarch instance. Each run
creates real check-ins and intentionally incomplete events. Use the
[two-pipeline configuration](../examples/config.json) in this checkout.

In one terminal, start at the repository root. Choose a free loopback
port. Keep this process running only for the duration of the test.

```sh
cargo build --release --locked
cd examples
NOMARCH_BIND=127.0.0.1:18080 ../target/release/nomarch
```

In a second terminal at the repository root, enter `bench/` and run a
fixed workload. Run the remaining commands in this guide from `bench/`.

```sh
cd bench
cargo build --release --locked
NOMARCH_BATCH_SIZE=64 target/release/nomarch-bench \
  --host http://127.0.0.1:18080 --users 2 --increase-rate 20 --iterations 10
```

Stop the server with Ctrl+C after checking the counts. The first
pipeline uses a five-hour tracking window. The second uses ten seconds.
Startup suppression can hide individual loss lines on the first run.

The default is four users and one ID per batch. Set `NOMARCH_BATCH_SIZE` to
1–13,000. Supply `--iterations` for a fixed workload or `--run-time 30s` for
a timed run. With neither option Goose runs until stopped. For timed tests,
use `--no-reset-metrics` to include ramp-up. Keep request and transaction
metrics enabled for the exit status and final JSON summary.

## Interpret the counts

Each user iteration runs all four transactions. Each transaction generates
a fresh batch of UUIDs and reuses those IDs across its services.

| Transaction | Services | Requests |
| --- | --- | ---: |
| Pipeline 1 Complete | step1, step2 | 2 |
| Pipeline 1 Missing | step2 | 1 |
| Pipeline 2 Complete | step2, step3, step4a, step4b, step5 | 5 |
| Pipeline 2 Missing | step2 | 1 |

For the example above, expect 80 successful transactions, 180 requests,
5,120 distinct IDs and 11,520 check-ins. Both Missing transactions are
successful when Nomarch accepts the partial report. Only 2,560 IDs should
complete. Check the server logs for the actual processing result.

The client requires HTTP 200 with an empty JSON object. An error body,
failed request or unreadable response stops that transaction. The process
returns a nonzero status for recorded failures or missing metrics. The last
line reports accepted requests and check-ins separately from IDs in fully
successful transactions. Earlier check-ins from a failed transaction may
already have reached the server.

## Compare server builds on Linux

`scripts/measure.py` uses Python 3 and Linux `/proc`. It starts each binary
in a temporary directory with two pipelines, sends prebuilt batches to one
of them over loopback, waits for expiry and checks the log counts. It sets
`NOMARCH_BIND` to `127.0.0.1:38981`. For older builds, change the hardcoded
bind address to that value before compiling. Use an unused port. Both
binaries must listen at the same address when launched in turn.

```sh
# Fresh processes, alternating order, 300,000 IDs sent to one service
python3 scripts/measure.py ./before ./after --trials 5

# After warmup, send the same IDs to both required services
python3 scripts/measure.py ./before ./after --complete --events 100000 --batch 2500 --window 2

# Repeat bursts in one process to observe retained memory
python3 scripts/measure.py ./after --cycles 8 --trials 1 --window 2
```

Read the per-trial rows and the median for each binary. A check-in is one
ID sent to one service. With `--complete`, each ID generates two check-ins.
The probe counts the final partial batch at its actual size.

| Fields | What the probe measures |
| --- | --- |
| `accepted_checkins_per_s` | Single-client throughput through the final HTTP response in each burst. Excludes deliberate waits between bursts. |
| `http_p50_ms`, `http_p95_ms`, `http_p99_ms` | Nearest-rank request latencies ending when the response body arrives. |
| `cpu_ms`, `cpu_ns_per_checkin` | CPU time across all server threads through expiry, both total and per check-in, measured with the process CPU clock. |
| `write_syscalls` | Increase in the server's Linux `/proc/PID/io` counter `syscw` through expiry. This includes other writes alongside reports. |
| `idle_KiB`, `peak_KiB`, `drained_KiB` | Resident memory before traffic, at the high-water mark and after expiry. RSS includes memory held by the allocator for reuse. |

An HTTP acknowledgement can arrive before the processor finishes. Compare
throughput alongside CPU cost and the verified completion and expiry counts.
Logs go to temporary files, so allow disk space for every completion and
post-warmup loss. Use the same CPU affinity, build profile, window, batch
size and log destination when comparing binaries.

Run the measurement checks with `python3 -B -m unittest discover -s scripts`.

## Historical Windows run

The original run below used an older client and server. Its status counts
predate response-body validation.

```yaml
 === PER TASK METRICS ===
 ------------------------------------------------------------------------------
 Name                     |   # times run |        # fails |   task/s |  fail/s
 ------------------------------------------------------------------------------
 1: push_events           |
   1: Pipeline 1 Complete |       123,649 |         0 (0%) |     2810 |    0.00
   2: Pipeline 1 Missing  |       123,466 |         0 (0%) |     2806 |    0.00
   3: Pipeline 2 Complete |       124,390 |         0 (0%) |     2827 |    0.00
   4: Pipeline 2 Missing  |       123,485 |         0 (0%) |     2806 |    0.00
 -------------------------+---------------+----------------+----------+--------
 Aggregated               |       494,990 |         0 (0%) |    11250 |    0.00
 ------------------------------------------------------------------------------
 Name                     |    Avg (ms) |        Min |         Max |     Median
 ------------------------------------------------------------------------------
 1: push_events           |
   1: Pipeline 1 Complete |      158.71 |        142 |         591 |        150
   2: Pipeline 1 Missing  |       79.02 |         70 |         168 |         72
   3: Pipeline 2 Complete |      396.73 |        217 |         465 |        360
   4: Pipeline 2 Missing  |       79.20 |         70 |         168 |         72
 -------------------------+-------------+------------+-------------+-----------
 Aggregated               |      178.81 |         70 |         591 |        140

 === PER REQUEST METRICS ===
 ------------------------------------------------------------------------------
 Name                     |        # reqs |        # fails |    req/s |  fail/s
 ------------------------------------------------------------------------------
 POST Pipeline 1 Complete |       247,099 |         0 (0%) |     5616 |    0.00
 POST Pipeline 1 Missing  |       123,466 |         0 (0%) |     2806 |    0.00
 POST Pipeline 2 Complete |       619,679 |         0 (0%) |    14084 |    0.00
 POST Pipeline 2 Missing  |       123,485 |         0 (0%) |     2806 |    0.00
 -------------------------+---------------+----------------+----------+--------
 Aggregated               |     1,113,729 |         0 (0%) |    25312 |    0.00
 ------------------------------------------------------------------------------
 Name                     |    Avg (ms) |        Min |        Max |      Median
 ------------------------------------------------------------------------------
 POST Pipeline 1 Complete |       79.09 |         33 |         491 |         72
 POST Pipeline 1 Missing  |       79.02 |         70 |         168 |         72
 POST Pipeline 2 Complete |       78.94 |          3 |         168 |         72
 POST Pipeline 2 Missing  |       79.19 |         70 |         168 |         72
 -------------------------+-------------+------------+-------------+-----------
 Aggregated               |       79.01 |          3 |         491 |         72
 ------------------------------------------------------------------------------
 Slowest page load within specified percentile of requests (in ms):
 ------------------------------------------------------------------------------
 Name                     |    50% |    75% |    98% |    99% |  99.9% | 99.99%
 ------------------------------------------------------------------------------
 POST Pipeline 1 Complete |     72 |     73 |    160 |    160 |    170 |    170
 POST Pipeline 1 Missing  |     72 |     73 |    160 |    160 |    168 |    168
 POST Pipeline 2 Complete |     72 |     73 |    160 |    160 |    168 |    168
 POST Pipeline 2 Missing  |     72 |     73 |    160 |    160 |    168 |    168
 -------------------------+--------+--------+--------+--------+--------+-------
 Aggregated               |     72 |     73 |    160 |    160 |    170 |    170
 ------------------------------------------------------------------------------
 Name                     |                                        Status codes
 ------------------------------------------------------------------------------
 POST Pipeline 1 Complete |                                       247,099 [200]
 POST Pipeline 1 Missing  |                                       123,466 [200]
 POST Pipeline 2 Complete |                                       619,679 [200]
 POST Pipeline 2 Missing  |                                       123,485 [200]
 -------------------------+----------------------------------------------------
 Aggregated               |                                     1,113,729 [200]
 ```
