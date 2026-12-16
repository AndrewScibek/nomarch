# Where can Nomarch catch a missed step?

[Docs](README.md) · [Example configuration](../examples/use-cases/config.json) · [Run the examples](#run-the-examples)

A new customer gets a welcome email. They can open their workspace, but
they can't invite teammates. Which signup missed the owner role? A count of
emails or a green worker health check can't answer that. Nomarch can
point you to the signup UUID that never checked in at `owner-access`.

| Environment | Question to ask | Example window |
| --- | --- | ---: |
| SaaS | [Can the owner use the new workspace?](#tenant-onboarding) | 5 min |
| SaaS | [Can the customer download the export?](#saas-export) | 15 min |
| Microservices | [Did the webhook change application state?](#webhook-delivery) | 2 min |
| Microservices | [Did cache and search see the same change?](#catalog-change) | 90 s |
| CI/CD | [Did the published build pass a smoke test?](#release-candidate) | 30 min |
| GitHub Actions | [Which test suite never reported a pass?](#github-checks) | 20 min |
| Kubernetes | [Is the intended revision serving requests?](#k8s-rollout) | 10 min |
| Kubernetes CronJobs | [Was the scheduled backup restored successfully?](#scheduled-backup) | 1 hr |

Use the [check builder](check-builder/README.md) to change which steps
are required and preview an incomplete report. To change the application
and see the result, [replay an incident](incidents/README.md).
Track [both sides of a meeting change](incidents/meeting-moved.md) or
[a missing box in a split order](incidents/split-shipment.md), then run
the same checks with `--fixed`.

## Run the examples

From the repository root, use a stable Rust toolchain and Python 3.9+
with its standard library. The onboarding, webhook, catalog and backup examples
use Python's `sqlite3` module.
Run all eight cases or name the ones you want.

```sh
cargo build --release --locked
python3 -B examples/use-cases/simulate.py
python3 -B examples/use-cases/simulate.py tenant-onboarding github-checks k8s-rollout
```

The [simulator](../examples/use-cases/simulate.py) starts a private
loopback process on a free port. It copies the selected configuration
into a temporary directory, shortens each window to two seconds, waits
out startup suppression and sends real HTTP requests. It verifies every
UUID, mask and missing service against stdout and stops the process.
You can run it without a cluster, GitHub runner or cloud account.
To watch those same scenarios over several scrape intervals, try the
[Grafana walkthrough](grafana.md#try-it-locally).

Every checkpoint gets two observations. The last required step sees
attempt A twice and misses B. Even the optional steps see both attempts.
Here's a pair of lines from `tenant-onboarding` with the log prefixes removed.

```text
event id 5083e920-9fae-4148-adac-c2e6217dca91 completed pipeline "tenant-onboarding" : 0b00000000000000000000000000001111
event id 7627feea-c2af-4373-a6f0-8d0606938d29 did not complete pipeline "tenant-onboarding" : 0b00000000000000000000000000001011 missing ["owner-access"]
```

Use the second UUID to find the relevant request in your application logs.
The missing name tells you where to look. The work could have failed, run
late, or succeeded while its check-in failed.

## Connect your own workers

Create a UUID for **one attempt**. Save it with the initiating request and
pass it through job arguments, message headers or workflow outputs. Keep
the UUID stable when retrying delivery. Give the next independent attempt
a new UUID, even for the same customer, commit or deployment.

For a job with several recipients, decide which deliveries can fail
independently. The [release notes example](announcements.md) follows
three workspaces across Python, Node.js and Go. One workspace skips
chat by choice and a second misses it by accident.

To try individual steps, start the server in `examples/use-cases` using
the original windows. Run each block in a separate terminal,
starting at the repository root.

```sh
server="$PWD/target/release/nomarch"
cd examples/use-cases
NOMARCH_BIND=127.0.0.1:18081 "$server"
```

```sh
export NOMARCH_URL=http://127.0.0.1:18081
id=$(python3 -c 'import uuid; print(uuid.uuid4())')
python3 examples/use-cases/report.py tenant-onboarding workspace-created "$id"
python3 examples/use-cases/report.py tenant-onboarding owner-access "$id"
python3 examples/use-cases/report.py tenant-onboarding schema-ready "$id"
```

The third request completes the attempt even if the email hasn't gone
out. On a fresh server, use the simulator to see an immediate example
of a missing check-in. During [startup suppression](operations.md#deadlines-and-retries)
Nomarch counts early incomplete expiries separately.

The [small client](../examples/use-cases/report.py) sends one request
per invocation and accepts several UUIDs for the same step. For sustained
traffic, batch IDs asynchronously, reuse connections and monitor
[rejections](operations.md#responses). Keep customer data, credentials and
message bodies out of check-ins. Route each pipeline and UUID to one
instance on a trusted network. The [two-instance example](routing.md)
shows how to split a batch when workers see IDs in different orders.

## SaaS

### tenant-onboarding

Alex creates two workspaces, Studio and Garden. A check for "Does Alex
own a workspace?" passes for both signups. The check needs to ask
**which workspace** Alex owns.

![Three workers share a signup UUID. The schema and welcome email succeed. At five minutes Nomarch reports the missing owner-access grant.](diagrams/tenant-onboarding.svg)

```sh
python3 -B examples/use-cases/simulate.py tenant-onboarding
```

The [onboarding example](../examples/use-cases/tenant_onboarding.py)
stores both workspaces and their membership rows in SQLite. It simulates
the welcome messages and queries the role by workspace **and** user.

| Workspace | Alex's role | Result |
| --- | --- | --- |
| Studio | Owner | Two role checks confirm the same signup. Its UUID completes once. |
| Garden | Viewer | The schema and email steps succeed. This UUID expires with `owner-access` missing. |

Record `workspace-created` after the workspace transaction commits. Send
the signup UUID to the schema and identity workers. Check in at
`schema-ready` after migrations succeed and at `owner-access` once the
owner can use their role. The welcome email is optional.

If only `owner-access` is missing, look up the role binding and the identity
worker's retry queue before provisioning anything again. Replaying a
check-in is safe inside the window. Running provisioning twice may create
a second workspace.

### saas-export

A customer requests two monthly seat reports. Both download links work
and both return HTTP 200. The customer opens June's file and sees May's
numbers again.

```sh
python3 -B examples/use-cases/simulate.py saas-export
```

The [export worker and probe](../examples/use-cases/saas_export.py)
render two CSVs, save the expected digest for each UUID and serve the
files on a temporary loopback port. A stale lookup points both links at
the first object. The probe downloads May twice and June once.

| Request | CSV the worker stored | Bytes the probe read | What Nomarch sees |
| --- | --- | --- | --- |
| May | `May,12` | `May,12` twice | One completion, even after the retry |
| June | `June,15` | `May,12` | `downloadable` missing at expiry |

Report `accepted` when the request is saved, `rendered` when the worker
finishes the CSV and `stored` after the object write succeeds. The
optional `notified` step records the notification. Only the probe can
report `downloadable` after it verifies the bytes for that request.
Nomarch sees the check-ins. The probe does the content comparison.

In production, use the intended access policy for the probe and keep
the digest, object path and signed URL in your application. Look up a
missing `downloadable` by export UUID to check the link mapping, cache
key, access policy and probe logs. If `rendered` is also missing, start
with the worker queue.

## Microservices

### webhook-delivery

A help desk turns incoming alerts into tickets. The first alert arrives
twice. The consumer opens a ticket, loses the acknowledgement and receives
the same message again. Meanwhile the next alert waits in the queue.

```sh
python3 -B examples/use-cases/simulate.py webhook-delivery
```

The [working example](../examples/use-cases/webhook.py) uses an in-memory
SQLite database and a queue. It checks both the application result and
Nomarch's output. The two UUIDs change on every run.

| Observation | First alert | Second alert |
| --- | ---: | ---: |
| Inbox write committed (`persisted`) | 1 | 1 |
| Message enqueued (`published`) | 1 | 1 |
| Ticket confirmed (`effect-committed`) | 2 | 0 |
| Tickets in the database | 1 | 0 |
| Mask at completion or expiry | `111` | `011` |

Each service reported twice. The second UUID still expires with
`effect-committed` missing. Each part of the system handles retries
at a different point.

1. The inbox maps the provider's delivery key to the same attempt UUID
   on every retry. The example confirms that a repeated delivery finds
   the existing row.
2. The ticket table has a unique constraint on the attempt UUID. The
   second insert finds the first ticket and the consumer can safely
   confirm the effect again.
3. Nomarch matches check-ins by pipeline and UUID. The second confirmation
   sets a bit that was already present for the first alert. It cannot
   fill the gap for the next one.

In a real service, retain the inbox, use a durable broker and report
`published` after broker acknowledgement. The example fails on a bad
monitoring response so the test can catch it. In an application, keep
monitoring retries separate from retries of the ticket write.

[Try the outbox example](outbox.md) to stop a sender after its first
successful POST. It reopens SQLite, resends the two UUIDs, then handles
a real HTTP 503 when the next alerts need space in the tracker.

For a busy worker, [batch several UUIDs in each POST](batching.md).
See how 36 check-ins fit in 12 requests and why a timer matters when
the queue goes quiet.

If the broker acknowledged the message but the final check-in is missing,
inspect redeliveries, the dead-letter queue and the consumer's transaction
log. Use an idempotency key in the consumer itself. Nomarch only deduplicates
observations.

### catalog-change

A shop changes a mug's title twice. The catalog publishes revision 41
and then 42. Both updates reach the cache and analytics workers. The
search worker receives 42 first, then 41, then a retry of 42.
Should the older revision replace the newer listing?

![Search keeps the newer title. Two confirmations complete revision 42 once. Revision 41 expires without search-visible.](diagrams/catalog-change.svg)

```sh
python3 -B examples/use-cases/simulate.py catalog-change
```

The [search example](../examples/use-cases/catalog_change.py) uses a
temporary SQLite table as a search index. A writer updates the listing
only when the revision advances. A second connection queries the saved
revision and title before reporting `search-visible`.

| Delivery | What the query finds | What Nomarch sees |
| --- | --- | --- |
| 42 · Teal mug | 42 · Teal mug | The UUID for 42 completes. |
| 41 · Blue mug | 42 · Teal mug | No check-in for 41. |
| 42 · Retry | 42 · Teal mug | The same UUID checks in again. |

Send `published` with one UUID per revision, `cache-invalidated` after
eviction and `search-visible` after a matching query. Cache and search
can finish in either order. `analytics` is optional. Reusing the product
ID for both revisions would hide which update reached search.

**Decide what customers need to see.** If every revision must be visible,
use the missing UUID to check message ordering, the indexer's offset and
refresh delays. If the product promises only the latest state, skipping
41 is intentional here. Track the revision selected for publication after
combining updates, or probe the latest version directly.

When the index is up to date, the search algorithm can still return
the wrong products. [Compare two versions](search-upgrade.md) with the
same queries and a list of expected IDs. One regression and one fix
leave the total number of passing checks unchanged.

## CI/CD

[Compare cleanup with the resulting cluster state](preview-cleanup.md)
when a pull request closes. The replay separates a canceled job, a
terminating namespace and a missing replacement.

[Follow four attempts to ship v42](release-path.md) from GitHub Actions
through a published ZIP to a Kubernetes route. The example uses one UUID
per attempt so you can tell which release reached each stage.

### release-candidate

Both published ZIPs match the SHA-256 digests recorded at build time.
The second ZIP was missing its stylesheet before it ever left the
builder. How do you catch that before deploying the site?

![The v41 and v42 downloads both match their digests. Only v41 includes site.css. Nomarch reports smoke-passed missing for v42.](diagrams/release-candidate.svg)

```sh
python3 -B examples/use-cases/simulate.py release-candidate
```

The [release example](../examples/use-cases/release_candidate.py) builds
two ZIPs in memory and saves each under its version in a mock registry.
It models a successful `signed` callback from CI without using keys.
The smoke test reads back each ZIP, checks the digest and looks for the
exact versioned page and a nonempty `site.css`. It confirms v41 twice.
The retry can't fill the gap for v42.

Give each build attempt a UUID. Keep its digest, registry location and
test logs with the CI run. Report `built` when the package is ready,
`signed` after signing succeeds and `published` after the registry
accepts it. Fetch that artifact and exercise it before reporting
`smoke-passed`. For a web app, you might serve the package in a temporary
environment and check that a customer can load the page and sign in.

A missing `smoke-passed` with the other three present narrows the search
to the test trigger, runner, artifact under test or reporting path. Keep
release gates in CI. Nomarch accepts observations in any order and cannot
enforce signing or block a deployment.

### github-checks

If both commands passed but a test suite may have been skipped, try
[seven passes for five distinct tests](incidents/ci-shards.md). That
example assigns a UUID to each planned job and verifies test names.

![The start job and Rust job check in with one UUID. At 20 minutes, the mask ends in 011 and Python's pass is missing.](diagrams/github-checks.svg)

The [GitHub Actions workflow](../examples/use-cases/github-actions.yml)
generates a UUID in a start job. Both test jobs use the same
[job output](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/pass-job-outputs).
The [matrix](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/run-job-variations)
runs Rust and Python independently. Each job reports its own pass only
after its tests succeed. The reporting steps may fail without turning a
passing test red.

Try the two outcomes locally. Run A sends `python-passed` twice and
finishes once. Run B gets no Python result. Its mask ends in `011`
because only `started` and `rust-passed` checked in. The simulator
uses a two-second deadline and runs without a GitHub connection.

```sh
python3 -B examples/use-cases/simulate.py github-checks
```

- To try this in GitHub Actions, set the `NOMARCH_URL` repository
  variable to a trusted endpoint reachable from the runners. Review the
  template and copy it into `.github/workflows/` before dispatching it
  manually. Both suites check out the triggering revision with read-only
  access. The server, reporter and tests travel together in one checkout.
- If `python-passed` is missing, look for a failed, skipped or cancelled
  job and check the reporting step. If the workflow never starts, no job
  can report `started`. Observe the expected dispatch separately to detect
  that case.

#### Match the UUID to a workflow attempt

Open the workflow run in GitHub and find **Nomarch · github-checks**
in the [job summary](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands#adding-a-job-summary).
A start job writes a row like this one.

| Run | Attempt | UUID | Start check-in |
| --- | --- | --- | --- |
| 87540 | 1 | `3e00f16c-0655-434a-90e0-918abb951ff7` | success |

Search Nomarch's stdout for the UUID. A successful start check-in means
Nomarch accepted the initial observation. The summary records the
[reporting step's outcome](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts#steps-context)
even when the workflow can continue after a monitoring failure.

GitHub keeps [the run ID and increments the attempt number](https://docs.github.com/en/actions/reference/workflows-and-actions/variables)
on a rerun. Suppose Rust passed in attempt 1 and Python failed.

| Action | What the example reports |
| --- | --- |
| Rerun only Python in attempt 2 | If the start job still belongs to attempt 1, the suite skips its check-in and explains why in its summary. A later pass cannot fill the first attempt's gap. |
| Rerun all jobs in attempt 3 | The start job generates a new UUID. Rust and Python can now complete this attempt together. |

The example puts the run ID, attempt and UUID in GitHub's summary
and sends only the pipeline, service and UUID to Nomarch. Keep the
endpoint on a trusted network reachable from the runners.

## Kubernetes

Running Nomarch itself in Kubernetes? [Try two processes locally](routing.md)
to see why different workers checking in through one Service can
produce two loss reports for the same successful attempt.

### k8s-rollout

Updating a ConfigMap without rolling out a new image? [Probe the file
and the running process separately](incidents/config-reload.md) to find
a ready Pod that still serves the old value.

To try a ready Deployment with a route that still serves the old version,
run the [local release example](release-path.md#try-it-locally). It needs
no cluster.

Assign a UUID to one deployment attempt. Report `applied` after the API
accepts the change. Capture the revision for **that** change in the
deployment tool. By default [`kubectl rollout status`](https://kubernetes.io/docs/reference/kubectl/generated/kubectl_rollout/kubectl_rollout_status/)
can follow a newer rollout. Pin the revision so a later deploy cannot
satisfy the earlier check.

Run the [rollout check](../examples/use-cases/k8s-rollout.sh) after the
deployment tool accepts the change. It reads an existing Deployment and
probes your application. It does not apply manifests. Use a POSIX shell,
`kubectl`, curl and Python. Replace the example values with your target,
the revision from that deployment and a URL that returns a plain-text
build ID. Keep `EVENT_ID` for a retry of this same attempt.

```sh
export NOMARCH_URL=http://127.0.0.1:18081
export KUBE_CONTEXT=staging NS=notes NAME=editor REVISION=42
export VERSION_URL=https://notes.example.invalid/version EXPECTED_BUILD=build-384
export EVENT_ID=$(python3 -c 'import uuid; print(uuid.uuid4())')
examples/use-cases/k8s-rollout.sh
```

| What happened | Last successful check-in if monitoring worked | Script result |
| --- | --- | --- |
| Revision 42 timed out or was superseded | `applied` | Fails before the route probe |
| The Deployment became ready but the route served an older build, redirected or failed | `rollout-ready` | Fails the version check |
| The route returned HTTP 200 and the exact build ID, with an optional line ending | `route-verified` | Succeeds |

A failed monitoring request produces a warning. A ready rollout with
`route-verified` missing is a reason to inspect the Service selector,
ingress routing and probe response. A single successful probe confirms
one response. Test additional routes or replicas separately when needed.

To check the examples **without a cluster**,
run the tests from the repository root. The rollout test uses a temporary
`kubectl` stand-in and a loopback HTTP server. It needs curl and a POSIX shell.

```sh
python3 -B -m unittest discover -s examples/use-cases
```

### scheduled-backup

A notes app stores text in SQLite and attachments on another volume.
Both backup Jobs finish. After a restore, one note opens with a broken
attachment. Which backup can you use?

![The first backup includes the database and attachment. The second contains a valid database alone. Only the first earns a restore check-in.](diagrams/scheduled-backup.svg)

```sh
python3 -B examples/use-cases/simulate.py scheduled-backup
```

The [local example](../examples/use-cases/scheduled_backup.py) writes
two snapshots to temporary directories and restores each into a fresh
database. Both pass [SQLite's integrity check](https://www.sqlite.org/pragma.html#pragma_integrity_check).
The verifier also checks the note's revision and compares the attachment's
SHA-256 digest with the one stored in the note. Backup A passes twice
under the same UUID. Backup B has no attachment. Its mask ends in `011`
and Nomarch names `restore-verified` as missing.

#### Connect the checks to a CronJob

Try the [bike-map example](bike-map.md) to see four completed Jobs
cover only three scheduled times and produce just two fresh updates.
You can also [check a saved Job list](bike-map.md#check-a-saved-job-list)
without starting Nomarch.

1. Have an independent observer record `expected` for each scheduled
   time. If the only observer runs inside the Pod, a missing Pod leaves
   no evidence in Nomarch.
2. Associate the [Job](https://kubernetes.io/docs/concepts/workloads/controllers/job/)
   and its snapshot with the planned UUID. On Kubernetes 1.32 or later,
   use the Job's [scheduled timestamp](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/#job-creation)
   and its owning CronJob's UID to look up that schedule slot. Track
   duplicate Jobs separately so a restore from one cannot validate another.
3. Report `job-complete` after the specific Job succeeds. Restore its
   snapshot in isolation and report `restore-verified` only after the
   application can read the expected data.

| Mask ends in | Start the investigation here |
| --- | --- |
| `001` | Check whether the controller created the Job, whether its Pods ran and whether the Job reported success. |
| `011` | Find the exact snapshot and inspect the restore logs, included volumes and application checks. |
| `111` | All three checks arrived for the UUID. Confirm the scope of the restore test before relying on it. |

No check-ins at all means Nomarch has no timer for this attempt.
Monitor the independent observer as well.

## Choose the window and capacity

The example windows and 10,000-ID limits illustrate the configuration.
Size each pipeline using the peak **new attempts per second** times its
window, then leave room for bursts. At 20 signups per second for five
minutes, about 6,000 IDs stay live even if most complete in seconds.
Longer windows also delay reports. Include queueing and retries when
choosing the deadline.

For a signup import that arrives on top of steady traffic, see
[Size Nomarch for bursts](capacity.md). It covers which batches fit
and which memory readings to check before setting a container limit.

Check the [metrics](operations.md#metrics) for rejected batches and
suppressed expiries alongside missing IDs. A restart discards live windows.
Keep durable records in your application for replay and reconciliation.
