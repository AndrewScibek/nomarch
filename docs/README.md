# Nomarch docs

Start with the [rubber duck race](../README.md#see-it-happen) to see how
one duplicate can hide a missing event. The [eight runnable use cases](use-cases.md#run-the-examples)
take the same idea into distributed applications and delivery systems.
Use the [offline check builder](check-builder/README.md) to edit one of
16 examples, inspect its report and save a configuration.
To compare a failure with the repaired application, [explore six recorded
incidents](incidents/README.md) offline or [reproduce one](incidents/README.md#try-one)
on your own machine.

With Go 1.23+, run `(cd ui && go run . -demo)` and choose
**Demo examples** in [the dashboard](http://127.0.0.1:18082). Investigate
[15 cases](../ui/docs/use-cases.md#compare-two-rollouts) without a
running Nomarch server.

| If you work on… | Try these examples |
| --- | --- |
| SaaS | [Check the owner role in the right workspace](use-cases.md#tenant-onboarding) · [Catch a download that serves last month's CSV](use-cases.md#saas-export) |
| Live events | [Change when the stage shows an encore poll](encore/README.md) · [Replay a saved JSON Lines log with two cutoffs](encore/README.md#try-a-saved-log) |
| Search | [Spot a regression hidden by equal pass rates](search-upgrade.md) · [Compare your own saved results](search-upgrade.md#try-saved-results-from-your-own-service) |
| Microservices | [Redeliver a webhook without opening two tickets](use-cases.md#webhook-delivery) · [Index product changes that arrive out of order](use-cases.md#catalog-change) |
| CI/CD | [Find a missing file in a published ZIP](use-cases.md#release-candidate) · [GitHub Actions test matrix](use-cases.md#github-checks) |
| Kubernetes | [Verify a rollout and the build it serves](use-cases.md#k8s-rollout) · [Catch a backup that omits attachments](use-cases.md#scheduled-backup) |
| Scheduling | [Find the meeting that kept both reminders](incidents/meeting-moved.md) |
| Fulfillment | [Find a carrier scan skipped at a page boundary](incidents/split-shipment.md) |
| GitHub Actions | [Detect a passing test job that ran the wrong suite](incidents/ci-shards.md) |
| Preview environments | [Check that cleanup retired the old namespace and preserved the replacement](preview-cleanup.md) |
| On call | [Find out why three alerts are still firing after a successful rollout](grafana-demo.md) |
| Configuration | [Separate a stale ConfigMap mount from a missed reload](incidents/config-reload.md) |
| Data and media | [Reconcile a repeated hour of radio plays](incidents/repeated-hour.md) · [Find the podcast segment that goes silent in mono](incidents/podcast-mix.md) |

## Run the examples

[Search the examples](../examples/README.md#find-an-example) by symptom,
platform or the tools you have installed. Try
`python3 -B examples/find.py webhook retries` for both a redelivered
webhook and a sender that restarts after committing a ticket.

Build the server from the repository root with stable Rust. With
Python 3.9+ and `sqlite3`, run all eight [application examples](../examples/README.md)
against a disposable server on a free loopback port.

```sh
cargo build --release --locked
python3 -B examples/use-cases/simulate.py
```

The simulator looks for `target/release/nomarch`. To compare a different
build, pass `--binary /path/to/nomarch`. To see the same events in the
[dashboard](../ui/README.md), follow the [live walkthrough](../ui/docs/walkthrough.md).
You can also [configure your own instance](operations.md#configure-the-process)
and [connect an existing client](operations.md#http-api).

## Guides

- [Find two missing bike-map updates behind four successful Jobs](bike-map.md).
  Replay the hour locally or check a saved Kubernetes Job list.
- [Send release notes to three workspaces](announcements.md). Compare
  three ways to track chat delivery across Python, Node.js and Go.
- [Move a workshop and watch a late reply undo the change](incidents/room-change.md).
  Check delivery and the final display against the same UUID.
- [Connect your own workers](use-cases.md#connect-your-own-workers) with a
  small Python client and the [HTTP API](operations.md#http-api).
- [Follow a release from GitHub Actions to Kubernetes](release-path.md).
  See why three attempts stop at different steps before v42 reaches the route.
- [Retry a check-in after a sender restart](outbox.md). Commit a ticket
  and its pending report together, then resend a batch without opening
  extra tickets.
- [Choose a webhook batch size](batching.md). Compare CPU time and
  check-in delay for a backlog and a steady stream of alerts.
- [Route check-ins across Kubernetes Pods](routing.md). Reproduce two
  misleading losses for one signup, then group each batch by UUID.
- [Operate Nomarch](operations.md) and choose deadlines, size the live
  window, handle rejected batches and monitor [Prometheus metrics](operations.md#metrics).
- [Choose which IDs reach stdout](log-output.md). Follow two CI attempts
  and see why a successful run can appear even with completion logs off.
- [Size for bursts](capacity.md) by counting new signups, workflow runs
  and rollouts. Compare live memory with what remains after expiry.
- [Import a Grafana dashboard](grafana.md) and watch a SaaS signup, a
  GitHub Actions run and a Kubernetes rollout miss different steps.
  See [why an empty queue can reject a rollout](grafana.md#why-can-an-empty-queue-reject-a-rollout).
- [Find the delivery behind a spike](investigation.md). Use the
  [Nomarch UI](../ui/README.md) to connect a missing ticket to a specific alert UUID and
  [explain gaps in a chart](investigation.md#a-gap-in-the-chart).
- [Try six Prometheus alerts](alerts.md) for failed scrapes, rejected
  requests, missed CI checks and sustained application losses.
- [Follow an event through the tracker](design.md) to see how the queue,
  UUID index, bitmask and deadline interact.
- [Compare performance](performance.md) and reproduce the CPU, memory and
  reporting measurements from local Git history. The [raw trial data](benchmarks/README.md)
  includes ordered, shuffled, one-ID and repeated-burst runs.
