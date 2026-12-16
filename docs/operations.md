# Operating Nomarch

[Use cases](use-cases.md) · [Run the example](../README.md#see-it-happen) · [Tracker design](design.md) · [Performance measurements](performance.md)

## Choose what a check-in means

Give each duck a UUID and keep it for the whole race. A sensor should
report a duck **after it passes the checkpoint**. For a worker that writes
a file, use the same rule and check in after the write succeeds. Checking
in when the job arrives would tell you only that the worker received it.

For a fan-out, require each branch that every event must visit. When a step
is required only for some events, [choose a pipeline for each path](announcements.md).
Mark a step optional only if every event may complete without it.
The `children` field documents relationships. Nomarch checks membership and
accepts out-of-order arrivals. It cannot deduce which branch a specific
event should have taken.

## Configure the process

To start from a working example, use the [offline check builder](check-builder/README.md).
Edit the names, required services and deadline, then save the pipeline
and replay its check-ins on a temporary server.

Start the binary in a directory containing `config.json`. Set `NOMARCH_BIND`
to choose the listener. The default `0.0.0.0:8080` accepts connections on
all IPv4 interfaces. Use `127.0.0.1:8080` for a local run. The same listener
serves health, events and metrics over HTTP. Restrict access to trusted
callers. Provide authentication and TLS outside Nomarch if needed.

Create the file in your working directory. The root JSON object contains
`version` and `pipelines`. Each entry in `pipelines` contains `name`,
`max_seconds_to_reach_end` and `services`. Supply the optional settings
on the pipeline where they apply. Each entry in `services` contains
`name`, `required` and `children`.

| Field | What to choose |
| --- | --- |
| `version` | A string printed at startup so you can identify the configuration. |
| `pipelines` | A nonempty array. Give each pipeline a unique, nonblank `name`. |
| `max_seconds_to_reach_end` | Positive whole seconds from the first observation. Allow for slow workers, retries, network delays and batching. |
| `max_tracked_events` | Optional positive limit on distinct live IDs **per pipeline**, including completed IDs. Omit it for time-based retention alone. |
| `log_completions` | Defaults to `true`. Set it to `false` to keep success counts and individual loss reports while skipping lines for successful IDs. |
| `log_metadata` | Defaults to `true`. Set it to `false` to skip lines that print request metadata and every UUID in the batch. See [how the two logging settings interact](log-output.md). |
| `services` | One to 32 services per pipeline. Each needs a unique nonblank `name`, a `required` boolean and a `children` array of names in the same pipeline. Use `[]` for a leaf. |

The [examples](../examples/README.md) include a
[four-second race](../examples/duck-race/config.json)
and a [two-pipeline configuration](../examples/config.json).
Choose the window for your workload before using either with real traffic.

The process validates the configuration before starting its workers.
Restart to load changes. A restart begins a fresh window for every ID.
Service names can recur in other pipelines. Matching is case sensitive.

Each instance tracks its own UUIDs. If you run several instances, use
[a stable destination for each attempt](routing.md#choose-a-routing-rule).
The routing guide includes a two-process example and Kubernetes rollout
considerations.

## Deadlines and retries

![Ada finishes at two seconds. Her duplicate sighting at three seconds produces no report. Bo still has no finish time after four seconds.](diagrams/window.svg)

- The processor records the time it first sees an ID. Every ID in a batch
  shares an observation time. A client timestamp or a retry cannot move
  the deadline.
- The last required check-in completes the ID. If all services are optional,
  the first check-in completes it. Nomarch keeps the completed record until
  expiry to absorb duplicates. Later optional steps do not change the
  reported mask.
- The processor checks expiry before each batch and on a one-second timer.
  A check-in at or after the deadline starts a new window. When idle, a
  loss report can appear on the next tick. Queueing and slow log output can
  delay processing further.
- During startup, IDs already in flight may have passed some services
  before Nomarch began listening. Loss reporting starts for new batches
  after one full window or three distinct completions, whichever comes
  first. Earlier IDs keep their startup classification. Their incomplete
  expiries increase `nomarch_events_suppressed_total`. Completions still
  count immediately.

## HTTP API

`GET /` returns JSON with `status`, `service_id` and the package `version`.
It checks HTTP liveness. Monitor the queue and rejection counters for
processor health.

`POST /events` accepts JSON for one configured pipeline and one service.
Use `Content-Type: application/json`. Media types with a `+json` suffix
also work. `events` must be a nonempty array of UUID strings.

```json
{
  "pipeline": "duck-race",
  "service": "bridge",
  "events": [
    "550e8400-e29b-41d4-a716-44665544000a",
    "550e8400-e29b-41d4-a716-44665544000b"
  ],
  "meta": {"source": ["example"]}
}
```

The optional `meta` object maps strings to arrays of strings. By default,
a nonempty object causes Nomarch to log the entire batch's UUIDs and
metadata, even with `log_completions` off. Set `log_metadata` to `false`
to skip that line. [Check the loaded setting](log-output.md#check-what-the-running-process-loaded)
on each instance. The same request validation and body limit apply
either way. Keep secrets and customer data out of metadata.

### Responses

| Status | Meaning and next action |
| --- | --- |
| `200` | `{}` means accepted in memory. Uncapped pipelines acknowledge queueing. Capped pipelines wait for the processor's admission decision. Completion and persistence are separate concerns. |
| `400` | Check JSON syntax, required fields, UUIDs and empty arrays. One malformed ID rejects the whole batch. JSON decode errors include line and column. |
| `404` | Check the pipeline and service names against the running configuration. |
| `413` | Split the batch. The 512 KiB limit applies to the declared content length and the decoded body, including compressed or streamed data. |
| `415` | Send a JSON content type. |
| `503` | Read the JSON error. A full queue or exceeded ID limit rejects the whole batch with `Retry-After: 1`. An unavailable processor or lost admission reply also returns 503. |

Use bounded retries with backoff and jitter. Reuse the original UUIDs after
a timeout or an uncertain response. Deduplication lasts only until the
original deadline. A batch with more distinct new IDs than the configured
limit can never fit in an empty window. Split it or change the limit.
The [outbox example](outbox.md#c-and-d-hit-the-id-limit) shows how a
sender can wait for capacity without repeating the application write.

## Size a pipeline

Estimate the peak number of IDs as **peak new IDs per second × window in
seconds**. Include bursts and the time to catch up on delayed work. A rate
of 100 new IDs/s over the `examples/config.json` sample’s 18,000-second window can retain
1.8 million IDs, even if every one completes in a second.

An ID limit bounds cardinality. Budget memory separately for the index,
expiry groups, report buffers, in-flight HTTP bodies, metadata, and the
**64 queued batches per pipeline**. A 512 KiB request can expand into many
allocations. Measure RSS under a representative mix of sizes and deadlines.
An allocator may retain memory for the next burst after all IDs expire.
The [capacity guide](capacity.md) works through a signup import, a CI
matrix and a Kubernetes rollout, with a repeated-burst memory test.

- At capacity, updates for known IDs still fit. A mixed batch that would
  introduce too many distinct IDs is rejected in full.
- If the queue fills, look for a slow stdout consumer and large bursts of
  expiries. Compare [batch sizes and a maximum wait](batching.md) for
  the traffic your workers receive. If you only need individual loss
  reports, try turning off both [logging settings](log-output.md).
- To scale out, partition by pipeline or consistently route each
  `(pipeline, UUID)` pair to one instance. Split batches by destination.
  A routing change inside the window can separate check-ins for one ID.

## Metrics

The [Grafana example](grafana.md) includes a dashboard and a Prometheus
configuration. Compare [tracked IDs and queued batches](grafana.md#why-can-an-empty-queue-reject-a-rollout)
on one instance before looking up individual event reports. The [alert examples](alerts.md)
include offline tests for counter resets, missed steps and recovery.

Scrape `GET /metrics` on the same listener. Pipeline series use only the
configured `pipeline` name. IDs, metadata and unknown route names never
become labels. Event counters, tracked IDs and the histogram update on
roughly one-second ticks. Queue depth is sampled at scrape time. Rejection
counters update at the failure. Use several scrapes for rates.

Each response includes all the configured pipelines. The server can
[reuse the text of an unchanged sample](benchmarks/server-scrapes/README.md)
while it updates other values. It reads Linux process statistics on
every GET. A flat counter alongside a rising CPU reading is possible
even when the only traffic is from monitoring.

| Question | PromQL per instance and pipeline |
| --- | --- |
| How many check-ins were processed per second, including retries? | `rate(nomarch_events_added_total[5m]) + rate(nomarch_events_updated_total[5m])` |
| How many IDs completed per second? | `rate(nomarch_events_completed_total[5m])` |
| Did any IDs expire incomplete outside warmup? | `increase(nomarch_events_incomplete_total[5m]) > 0` |
| How many incomplete IDs were suppressed during startup? | `increase(nomarch_events_suppressed_total[5m])` |
| How many IDs occupy slots, including completed IDs? | `nomarch_tracked_events` |
| What is the current ID limit, with zero meaning uncapped? | `nomarch_tracking_limit_events` |
| How many seconds does the running process keep each ID? | `nomarch_tracking_window_seconds` |
| How many batches are waiting? | `nomarch_queued_batches` |
| Is individual completion logging enabled? | `nomarch_completion_logging_enabled` |
| Can tagged batches print their UUIDs and metadata? | `nomarch_metadata_logging_enabled` |
| How long do 95% of batches take to process, in seconds? | `histogram_quantile(0.95, rate(nomarch_batch_processing_seconds_bucket[5m]))` |
| How many CPU cores does the process use on Linux? | `rate(process_cpu_seconds_total[5m])` |
| What is its resident memory on Linux? | `process_resident_memory_bytes` |

Read the [capacity gauges](capacity.md#confirm-the-running-settings)
per instance. Older releases can omit either setting.

Both logging gauges describe the settings read at startup. A value of
`1` means enabled, `0` means disabled and a missing gauge means unknown.

The histogram includes report writes for accepted batches. It excludes
HTTP parsing, queue wait, admission checks and expiry. A slow backlog can
therefore coexist with a low processing time. Watch
`nomarch_queue_full_total`, `nomarch_limit_rejected_total` and
`nomarch_unavailable_total` for rejected or uncertain batches.

### Investigate a missing event

1. Check `nomarch_events_incomplete_total` and the rejection counters for
   the affected pipeline. `nomarch_events_expired_total` counts **all**
   expired IDs, including successes.
2. Find the UUID in stdout. `missing ["finish"]` means no check-in for
   that required service reached this window. Check its work queue, worker
   logs and check-in responses. A late report can start a new window.
3. Check for a restart, a routing change, or a deadline shorter than normal
   processing time. Completion and expiry counts describe different moments.
   Dividing their rates over a short interval can give misleading results.

Nomarch writes reports to stdout on a best-effort basis. It has no durable
receipt store or built-in alert delivery. On orderly shutdown the processor
drains admitted batches after HTTP workers stop. It does not wait out the
remaining windows or synthesize losses for still-live IDs.
