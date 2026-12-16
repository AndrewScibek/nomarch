# Choose which event IDs reach stdout

[Configure a pipeline](operations.md#configure-the-process) · [Inspect a missed check-in](investigation.md) · [Read the metrics](operations.md#metrics)

A busy webhook worker may need one log line for every missed delivery
and just a count for successful ones. A release engineer may want a
record of every successful stage for [UUID lookup](../ui/docs/operations.md#look-up-a-uuid).
Choose the output separately on each pipeline.

| What you want to keep | `log_completions` | `log_metadata` |
| --- | --- | --- |
| Success reports and a list of IDs for each tagged batch, the default | `true` | `true` |
| Success reports without the extra lists of IDs | `true` | `false` |
| Tagged batch lines without individual successes | `false` | `true` |
| Only individual losses, summaries and operational logs | `false` | `false` |

Both fields take JSON booleans. Omitting a field enables that output.
A pipeline with both fields off **still logs the UUID and missing services
for a reportable loss**. It still updates counters, deadlines and metrics.
Keep secrets and customer data out of tags and restrict access to logs.

## Two CI runs, one missing check-in

Take the [GitHub Actions pipeline](release-path.md#github-checks) after
[warmup](operations.md#deadlines-and-retries). A and B stand for two
distinct run UUIDs. The first POST reports `started` for both and carries
`{"suite":["nightly"]}` in `meta`. The next reports `rust-passed` for
both. The last reports `python-passed` for A alone. Those two requests
omit `meta`.

![The tagged batch can reveal both UUIDs even with success reports off. Run A completes. Run B expires missing python-passed under every setting.](diagrams/log-output.svg)

We checked all four combinations using the [sample configuration](../examples/use-cases/config.json)
with a two-second window. With both flags off, **only B appeared in
stdout**. Turning on metadata made A appear again in the first batch
line. That line tells you an ID arrived in an admitted batch. Look for
a completion report to find out whether all the required steps arrived.

Every run processed three batches and recorded two new IDs, three
updates, one completion and one incomplete event. After both IDs
expired, the tracked count was zero. B's loss report always named
`python-passed`. The completion and loss counts mean the same thing
with either flag off.

## Check what the running process loaded

1. Check the target pipeline's two booleans in `config.json`. Restart
   Nomarch to apply changes. [Plan for the loss of its in-memory window](routing.md)
   before restarting an instance that has live traffic.
2. Read `GET /metrics` on that instance. Find the rows for the same
   `pipeline`. A value of `1` enables the output and `0` disables it.
   The gauges are available before the first batch arrives.
3. Repeat on each instance that receives the pipeline. In
   [Nomarch UI](../ui/docs/operations.md#check-what-nomarch-logs),
   select the pipeline and compare **Server** with **File**. The file
   column comes from the configuration the UI read at startup.

| Gauge | Meaning |
| --- | --- |
| `nomarch_completion_logging_enabled` | Attempt to write one success line when an ID completes. |
| `nomarch_metadata_logging_enabled` | Attempt to write a batch line when the request has a nonempty `meta` object. |

**A missing gauge leaves the setting unknown.** Older binaries can
accept a file with `log_metadata` set to `false`, ignore the field and
continue to write tags and IDs. The health endpoint alone cannot
distinguish these versions. Omit `meta` at the sender if you need to
avoid those lines before a rollout finishes.

## Why the batch line matters

A 5,000-ID batch contains 180,000 UUID characters. The separating commas
and spaces plus two brackets bring the list alone to **190,000 bytes**,
before the log prefix and tags. Retrying an identical tagged batch can
print the entire list again even when all its IDs already completed.

In [a 360-process comparison](benchmarks/log-output/README.md), 100
tagged requests for 250,000 successful IDs produced 19,009,300 bytes
of batch lines and 39,750,000 bytes of completion lines. Turning off
only metadata kept all the searchable success reports. Turning off
both settings still kept every loss report. The CPU cost fell, while
the HTTP acceptance rate varied across runs.

A malformed `meta` still gets a `400` response and tags count against
the 512 KiB body limit. With metadata logging off, the HTTP worker
keeps tags out of the queue. If **all pipelines** discard them, it
also validates the strings without building a map. In a
[controlled HTTP test](benchmarks/tag-validation/README.md#does-it-also-save-cpu-over-http)
this saved 57–58% of server CPU per request for a 1,200-key map.
Two short values showed little change. If workers can omit unused
tags, that also saves network bytes and parsing work.

Stdout is best effort. A blocked writer can delay the processor and
fill its [queue](operations.md#size-a-pipeline). A gauge shows what the
process intends to write. Check the destination separately for dropped
or truncated lines.
