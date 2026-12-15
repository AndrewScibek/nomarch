# Nomarch

Nomarch tracks UUIDs through configured pipelines. Each service reports the
IDs it saw. Nomarch logs completion as soon as every required service has
checked in, and names missing required services when an incomplete ID expires.

## Run locally

Use a recent stable Rust toolchain and run from the directory containing
[config.json](config.json). The default listener is `0.0.0.0:8080`. For a
local test, bind to loopback.

```sh
NOMARCH_BIND=127.0.0.1:8080 cargo run --release --locked
```

In another terminal, send the same UUID to the two services in `pipeline1`.

```sh
curl -fsS http://127.0.0.1:8080/
for step in step1 step2; do
  curl -fsS http://127.0.0.1:8080/events \
    -H 'Content-Type: application/json' \
    -d '{"pipeline":"pipeline1","service":"'"$step"'","events":["550e8400-e29b-41d4-a716-446655440000"]}'
done
```

The server logs one completion. It keeps the ID until the original deadline
so retries and optional check-ins cannot create a second incomplete event.

## Check-in API

`POST /events` accepts JSON up to 512 KiB. Each request covers a single
service in a single pipeline. The `events` array must contain at least one
UUID. The optional `meta` object maps strings to arrays of strings. Nomarch
logs nonempty metadata with the IDs. Keep sensitive values out of it.

```json
{
  "pipeline": "pipeline2",
  "service": "step2",
  "events": [
    "550e8400-e29b-41d4-a716-446655440000",
    "550e8400-e29b-41d4-a716-446655440001"
  ],
  "meta": {"source": ["example"]}
}
```

| HTTP status | Meaning |
| --- | --- |
| 200 | The whole batch was accepted in memory. The response is `{}`. |
| 400 | Invalid JSON, missing fields, an empty batch or an invalid UUID. Fix the request before retrying. |
| 404 | The configured pipeline or service was not found. |
| 413 | Split the payload into smaller requests. |
| 503 | The queue is full, the event limit would be exceeded or the processor is unavailable. Retry with backoff. |

One invalid UUID rejects the entire batch. Older clients that relied on
silent filtering or read only the HTTP body should check the response status.
The server keeps state in memory and writes reports to stdout. A restart
loses all outstanding IDs. `GET /` reports process health and build version.

## Configure pipelines

The top-level object contains a version string and a nonempty `pipelines`
array. Pipeline names must be unique. Within each pipeline, define 1–32
uniquely named services. Each service has a `name`, a `children` array of
service names in the same pipeline, and a `required` flag. The children
describe the graph. Reports may arrive in any order. When every service is
optional, the first report completes the ID.

- `max_seconds_to_reach_end` is a positive integer. The processor starts
  the window on first observation. An update at or after the deadline
  starts a new window. Idle processors check expiry once per second.
- `max_tracked_events` is an optional positive integer per pipeline. If a
  batch would exceed this many distinct active IDs, the processor rejects
  it in full. Updates to existing IDs still work at capacity. Completed IDs
  occupy slots until expiry. Omit the field for time-based retention alone.
- Each pipeline has a queue of 64 batches. A full queue returns 503 without
  blocking an HTTP worker. With a configured ID limit, the handler also
  awaits the processor's admission decision.

During startup, Nomarch suppresses loss reports for IDs first seen before
one full window has elapsed or three distinct IDs have completed, whichever
comes first. A batch shares one observation time. Completions are visible
throughout startup. Per-second summaries include suppressed losses.

## Size and verify a deployment

Estimate the active ID count by multiplying peak distinct IDs per second by
the window in seconds. For example, 100 new IDs per second over the sample
18,000-second window can retain 1.8 million IDs. Allow space for queued
batches, metadata, the ID table and growth during bursts. An ID limit controls
cardinality, not process bytes. For horizontal scaling, route every check-in
for the same pipeline and ID to the same instance.

```sh
cargo test --locked
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
```

Use [Nomarch Bench](https://github.com/AndrewScibek/nomarch-bench) for the
four sample workloads and a Linux before-and-after memory probe.
