# How many webhook check-ins belong in one request?

[Docs](README.md) · [Webhook example](use-cases.md#webhook-delivery) · [Run the code](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/use-cases/batching.py)

The runnable files are in the [private examples checkout](README.md#run-the-examples).
Start the commands below in the `nomarch` directory.

A help desk has 4,096 alerts waiting. The inbox, broker and ticket worker
each have one check-in per alert. Sending all 12,288 observations one at
a time gives the last alert a long wait, even if each POST is fast.

Now imagine an empty queue and a new alert every two milliseconds.
Waiting to fill a large batch can delay the first alert. Give the sender
two reasons to flush. Send when the batch fills **or when the oldest
check-in reaches its wait limit**, whichever comes first.

## Try twelve alerts

From the repository root, use a stable Rust toolchain and Python 3.9+
with its standard library.

```sh
cargo build --release --locked
python3 -B ../nomarch-examples/examples/use-cases/batching.py
```

The script starts a temporary Nomarch process on loopback. Each of
three services has its own queue with room for four check-ins and a
10 ms timer. The script plans the arrival times in advance, replays
the schedule with real HTTP requests and prints the planned send
times for the ticket worker.

![The first eight ticket observations fill two requests. Two timers send a single check-in and then three more, including a retry of A. L never checks in.](diagrams/webhook-batches.svg)

The inbox and broker each report alerts A through L. The ticket worker
repeats A in place of L. Every service sent 12 observations. Nomarch
still identifies the specific alert missing `effect-committed`.
To see the 12 requests and the affected UUID together, follow the
[dashboard walkthrough](investigation.md#reproduce-the-missing-check-in).

```text
 3 ms · size  · 4 check-ins
 7 ms · size  · 4 check-ins
50 ms · timer · 1 check-in
70 ms · timer · 3 check-ins
Verified 36 check-ins in 12 requests, 11 completions and 1 loss.
```

A timer starts with the first check-in in an empty queue. Later arrivals
leave that timer alone. If an arrival and a timer coincide, this example
sends the waiting group first. In a running worker, schedule a wake-up
even if no new work arrives. Otherwise the lone check-in
for alert I could wait forever.

## What changes with traffic?

The [benchmark](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/use-cases/measure_batches.py) uses the same
three services. This time every alert completes. It compares different
batch sizes on the [same server build](https://github.com/AndrewScibek/nomarch/commit/7a885854f90a5d3d8e2b460c53991955ac2ce481).
Each row below summarizes eight fresh processes. Times are in milliseconds.

- **HTTP p95** times a request from send to the full response.
- **Check-in p95** times each check-in from its scheduled arrival
  until its POST receives HTTP 200. It includes buffering, the wait
  behind earlier requests and time in the HTTP client.
- **Server CPU** adds CPU time across Nomarch threads. The client runs
  separately. **Elapsed** measures the first scheduled arrival through
  the last acknowledgement.

### A backlog of 4,096 alerts

All 12,288 check-ins are ready at the start. Each batch fills without
waiting for its timer. With 64 IDs per request, this sender cleared
the backlog in **60 ms instead of 3.98 seconds**. HTTP p95 barely
changed. Most of the saving came from avoiding 12,096 round trips.

| Max IDs | POSTs | Server CPU | Elapsed | HTTP p95 | Check-in p95 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 12,288 | 665.26 | 3,980.90 | 0.497 | 3,788.26 |
| 8 | 1,536 | 77.85 | 448.86 | 0.431 | 427.45 |
| 64 | 192 | 11.41 | 59.73 | 0.498 | 56.80 |
| 512 | 24 | 2.47 | 10.65 | 0.572 | 10.22 |

The 512-ID batches took a little longer per POST, but the last
check-ins spent much less time behind other requests. Across the
eight paired rounds, the server used 98.4% less CPU at 64 IDs per
request and 99.6% less at 512 than at one. These are changes to the
sender on the same build.

### A steady 500 alerts per second

The sender handles 512 alerts with a 10 ms timer. **Sending immediately
gave the lowest check-in p95**. A group of four took 6 ms to fill.
At a limit of 64, the timer fired after just five arrivals. Each
service sent 102 groups of five and a final pair.

| Max IDs | POSTs | Server CPU | Elapsed | HTTP p95 | Check-in p95 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1,536 | 96.18 | 1,023.13 | 0.562 | 1.39 |
| 4 | 384 | 28.51 | 1,023.26 | 0.596 | 7.19 |
| 64 | 309 | 24.53 | 1,031.28 | 0.700 | 11.33 |

The four-ID limit saved 70.0% of server CPU in the median pair.
Increasing the limit to 64 saved just 75 more requests and put
check-in p95 above 10 ms. The timer sets a target for sending.
It cannot guarantee when an acknowledgement will arrive.

## Choose a policy for your workers

- **SaaS webhooks and catalog updates** often arrive in bursts. Start
  with the size of a group your broker or outbox already hands you. If
  one sender is falling behind, compare larger groups using the total
  check-in delay.
- **GitHub Actions jobs and Kubernetes rollouts** can be minutes apart.
  Send those check-ins immediately. A worker can go away before a timer
  fires, and the next job may never share its process.
- **Keep a queue per destination, pipeline and service.** One POST
  applies the same service bit to every UUID. [Route by UUID](routing.md)
  before batching when several Nomarch instances share the traffic.
- **Bound both the count and the encoded bytes.** The
  [HTTP API](operations.md#http-api) limits decoded bodies to 512 KiB.
  A malformed UUID or an exceeded ID cap can reject a whole batch.
  An [outbox](outbox.md) can preserve unsent UUIDs across a restart.

The sender's wait limit is separate from the
[tracking window](operations.md#deadlines-and-retries). The first
observation processed by Nomarch starts that window. If another worker
holds a check-in for too long, the ID can expire before that batch arrives.

## Reproduce the measurements

Use Linux with Python 3.9+ and the release binary built above. Run from the
repository root. The benchmark writes CSV to stdout and needs no running
server.

```sh
python3 -B ../nomarch-examples/examples/use-cases/measure_batches.py --trials 8 > trials.csv
python3 -B docs/benchmarks/webhook-batches/summarize.py trials.csv
```

The [recorded run](benchmarks/webhook-batches/trials.csv) used
x86-64 Linux in WSL2 on an Intel Core i7-14700F, Rust 1.100.1
and Python 3.12.14. The client ran on CPU
12 and each child inherited CPUs 0, 2, 4 and 6. To use the same layout
where those CPUs are available, run

```sh
taskset -c 0,2,4,6,12 nice -n 14 python3 -B ../nomarch-examples/examples/use-cases/measure_batches.py \
  --client-cpu 12 --trials 8 > trials.csv
```

Each round uses the same seeded UUIDs for every size in a workload.
Odd rounds start with the smallest batch and even rounds reverse the
order. One Python client pre-encodes JSON, warms one loopback HTTP
connection and waits for each response before sending the next batch.
All three observations for an alert become ready together. The steady
profile uses scheduled arrival times even when the client falls behind.

The server uses a 10,000-ID cap, a 120-second window and completion
logging. HTTP 200 confirms admission. Nomarch can still be writing
reports after the client receives the response. The CPU clock runs
through 20 ms after the final response. A later write would fall outside
that measurement. The script then checks every UUID and mask and waits
for published metrics to verify the counters.

The CSV's `body_bytes` counts request JSON alone. The timed work
excludes client encoding, expiry, TLS, broker work and database
writes. The result describes a single sequential sender. Concurrent
clients and other networks may behave differently.

The [summary script](benchmarks/webhook-batches/summarize.py) reports
medians of each timing column. Each p95 uses the nearest rank within
one process. CPU percentage changes compare each size to one ID per
request in the same round, then take the median of those percentages.
Run the script without arguments to check the recorded data.
