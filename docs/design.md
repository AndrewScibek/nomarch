# How Nomarch tracks an event

[Use cases](use-cases.md) · [Run a signup](../README.md#see-it-happen) · [Operations](operations.md) · [Measurements](performance.md)

The work splits at a queue. HTTP workers decode and route batches. One
processor per pipeline owns every live ID in that pipeline. Only that
processor decides whether an ID is new, which services have checked in,
and when the ID expires. Two simultaneous requests cannot both claim the
last available slot.

## From HTTP to the processor

1. [Read the body](../src/request.rs). Nomarch checks the content type,
   declared length and decoded size. A body that arrives in one chunk can
   be parsed in place after the stream ends. Larger bodies are assembled
   within the 512 KiB limit.
2. **Validate the full request.** For a large array of quoted, hyphenated
   UUIDs, Nomarch asks Serde to check the surrounding JSON and confirm
   which brackets belong to `events`. It decodes UUIDs directly from
   bytes, using SIMD where supported. [Indented arrays and metadata](benchmarks/request-layouts/README.md)
   can use the same path. Small requests, escaped UUIDs and errors go
   through the general decoder. A bad final UUID rejects the entire batch.
3. [Look up the route](../src/main.rs). A shared table maps the pipeline
   and service names to a sender and one bit. No worker needs to copy the
   configuration per request. The worker drops tags before queueing
   on pipelines with `log_metadata` off. When all pipelines turn it off,
   the [metadata decoder](benchmarks/tag-validation/README.md) validates
   every key and value without constructing a map.
4. **Enqueue or reject.** A nonblocking send keeps a backed-up pipeline
   from tying up an HTTP worker. Uncapped pipelines can acknowledge here.
   A capped pipeline replies asynchronously after its processor checks
   the batch against the live window.

## A record for each distinct UUID

In the [four-second test configuration](../examples/duck-race/config.json), the pond sensor
reports `[A, B, A]` at time zero. One second later the bridge reports
`[B, C]`. A and B keep their original deadlines. Only C needs a new record
in the second batch.

![The hash index points to A, B and C in arrival order. A and B share an expiry group at four seconds. C expires at five.](diagrams/index.svg)

[Window](../src/processor/window.rs) keeps three pieces of information in
each record. The UUID takes 16 bytes, the service mask 4, and a cached
keyed hash 8. Storing the hash as native bytes makes the record 28 bytes on
the tested target. This is **only the record size**. The index, spare
capacity, expiry groups and the rest of the server also use memory.

- **Index.** A hash table stores positions in the arrival sequence. A
  lookup compares the full UUID at the candidate position. Hash collisions
  cannot merge different IDs. Resizing the table scans records in order
  and reuses their stored hashes.
- **Pages.** Records live in pages of 1,024. Removing the first page
  leaves all surviving positions valid. A small pipeline pays for some
  unused page space. Large windows can release old pages without shifting
  every newer record.
- **Ordered batches.** After finding an ID, the processor checks whether
  the next UUID is its exact neighbor. A different order, gap or duplicate
  falls back to the index. The hint ends with the batch.
- **Admission.** If the raw batch count fits the remaining space, every
  possible set of distinct new IDs fits. Otherwise the processor checks
  membership and counts distinct additions before modifying records. At
  capacity the first unknown ID is enough to reject the batch.

## Completion is a bit test

The first service in the configuration owns the least significant bit.
In the demo, the pond sets `0001`, the bridge sets `0010`, the finish sets `0100`
and the optional photo sensor sets `1000`. The required mask is `0111`. Nomarch
prints all 32 bits in the log.

```text
seen = seen | service_bit
complete = (seen & required) == required
```

A second pond sighting for A leaves its mask unchanged. The bridge update
moves B from `0001` to `0011`. If the finish sensor now reports B, its mask becomes
`0111` and the processor records a completion immediately. It retains that
record and skips later updates to its mask until expiry. This both absorbs
retries and prevents a late optional check-in from creating a false loss.

## Expire only what is due

The [tracker](../src/processor.rs) timestamps batches with a monotonic
clock. All IDs in one pipeline have the same window length. First
observations therefore expire in arrival order. A group stores an
observation time, the number of new records and a startup flag. Retries
create no new groups. Group counts sum to the number of live IDs.

With no IDs due, one check of the oldest group is enough. At four seconds
in the diagram, Nomarch removes the first two records and leaves C alone.
When a large majority expires together, rebuilding the index from the
survivors saves a lookup for every outgoing ID. If the entire window is
due and every ID completed, it can be cleared in bulk. A whole window
of startup IDs can also be cleared after counting suppressed losses.

The processor trims excess capacity on its timer. It leaves headroom for
the next batch so a stable window avoids repeated resizing. Growing an
index still takes time proportional to its size. A large expiry with many
missing services still has to write a report for every reportable loss.

## What reaches stdout and Prometheus

The [report writer](../src/processor/reports.rs) caches a timestamp prefix
and seven recent report endings. Each pipeline has its own cache. The
mask modulo seven selects a slot. The full mask determines whether that
slot can be reused.

- A matching mask reuses the entire ending.
- If only optional bits changed, the missing required workers are the
  same. The writer replaces just the 32 binary digits in the cached line.
- If the missing set changed, it walks the missing bits from lowest to
  highest and appends the corresponding names in configuration order.
  The writer quotes each service name once when the pipeline starts.

For example, `0011` and `1011` both lack the owner grant in the
[signup example](use-cases.md#tenant-onboarding). They use separate
cache slots. With eight optional workers there can be 256 different
masks for the same missing grant, so collisions are frequent. See
[measurements for both patterns](benchmarks/reporting/README.md).

The processor formats reports in its own buffer and writes
roughly 64 KiB at a time, flushing the remainder after a batch or expiry.
A single completion need not wait for another request. Lines in a chunk
share its timestamp, so the timestamps are unsuitable for measuring
individual processing latency.

`log_completions: false` skips success formatting and writes. The
[separate metadata setting](log-output.md) controls a batch line that
can contain thousands of IDs. It runs after admission and before the
processor updates the tracker. Either setting leaves loss reports,
summaries and metrics intact.

Slow output can block that processor and create queue pressure.
The [metrics endpoint](../src/metrics.rs)
publishes counters and the processing histogram in batches to keep shared
counter updates out of the per-ID loop.

A separate [metadata experiment](benchmarks/metadata/README.md)
compares formatting the UUID list one ID at a time and in groups. It
shows why a faster formatter can have mixed results for a whole server.

## Check the invariants

```sh
cargo fmt --check
cargo test --locked
cargo test --locked --release
cargo clippy --locked --all-targets -- -D warnings
python3 -B -m unittest discover -s scripts
```

The [tracker tests](../src/processor/tests.rs) compare a rolling workload
against a reference map and exercise simultaneous senders at the ID limit.
The [HTTP tests](../src/api_tests.rs) cover atomic rejection, compressed
and fragmented payloads, and bounded queues. The decoder tests in
[request.rs](../src/request.rs) compare the fast path with Serde after
mutating bytes throughout a batch.
