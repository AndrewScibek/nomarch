# Which UUID should I send?

[All examples](../examples/README.md) · [Configuration](../examples/use-cases/config.json) · [HTTP API](operations.md#http-api)

Give one UUID to **the item you may need to recover**. Keep it through
retries. Generate a fresh one for a new attempt.

## Run the examples

From the repository root, run `make signup` or `make webhook`.
Open the printed dashboard URL, select the UUID under **Loss reports**
and choose **Service map**. Press Ctrl+C to stop.

For terminal output alone, use stable Rust and Python 3.9+ with SQLite.

```sh
cargo build --release --locked
python3 -B examples/use-cases/simulate.py tenant-onboarding webhook-delivery
```

```text
tenant-onboarding   1 complete, 1 missing owner-access
webhook-delivery    1 complete, 1 missing effect-committed
```

Add `--reports` for UUIDs and masks. The simulator uses a temporary
local server and two-second deadlines.

## tenant-onboarding

**One UUID per signup.** Alex gets a welcome email from both Studio and
Garden. The [membership check](../examples/use-cases/tenant_onboarding.py)
finds an owner role in Studio and a viewer role in Garden.

A check by user alone would pass twice. Check the **workspace and user**
together. Garden is missing `owner-access` even though the mailer succeeded.

## webhook-delivery

**One UUID per alert.** The [consumer](../examples/use-cases/webhook.py)
processes the first alert twice. A unique delivery ID keeps the ticket
count at one. The second alert stays in the queue.

| Alert | Queue accepted | Ticket confirmations | Tickets |
| --- | --- | ---: | ---: |
| `alert-41` | Yes | 2 | 1 |
| `alert-42` | Yes | 0 | 0 |

The terminal pairs `alert-42` with its UUID. Nomarch reports that UUID
with `effect-committed` missing. Look it up before retrying. If a ticket exists,
check the [reporting client](outbox.md).

## Connect your own workers

1. Save a UUID alongside the original request. Pass it to each worker.
2. Report each step after checking the result. Send only the pipeline,
   service and UUIDs to [one tracker](routing.md).
3. On a missed step, check the worker's logs and the
   [reporting response](operations.md#responses). A missing check-in
   can also mean a delayed or failed report.

With [the server running](../README.md#run-the-server), use this from
another terminal in the repository root to complete one signup.

```sh
export NOMARCH_URL=http://127.0.0.1:8080
id=$(python3 -c 'import uuid; print(uuid.uuid4())')
for step in workspace-created schema-ready owner-access; do
  python3 examples/use-cases/report.py tenant-onboarding "$step" "$id"
done
```

The third check-in completes the signup. Email is optional.

For CI/CD, [pass one UUID through GitHub Actions, packaging and Kubernetes](release-path.md).
