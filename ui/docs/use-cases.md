# Eight investigations to try in the demo

[Quick start](../README.md) · [Operator guide](operations.md) · [Connect a live server](walkthrough.md)

The release passed CI, the package is in the registry and customers
still see the old site. Where would you look first?

Start the dashboard from `ui/` with Go 1.23 or later.

```sh
go run . -demo
```

Open [the dashboard](http://127.0.0.1:18082) and choose **Demo examples**
beside the page title. If that port is busy, add `-listen 127.0.0.1:0`
and open the address printed at startup. The demo generates an hour of
history and keeps it moving. It makes no requests to your applications,
cluster or CI provider.

## Compare two rollouts

1. Choose **Kubernetes rollout** and **Ready**. The Deployment reported
   readiness. The check for the version customers receive is missing.
   Request the page through the customer route and compare its build ID
   with the one you shipped.
2. Choose **Open loss report**, then **Look up this UUID**. The same
   release completed `github-checks` and `release-candidate`. Expand
   **Observed mask** on either stage to check which workers reported.
3. Press Escape twice to return to the examples. Select **Readiness
   unconfirmed**. This is a different UUID. The rollout was applied,
   but neither readiness nor the route check came back. First check
   the new replicas. The route probe might never have run.

![In the Ready example, applied and rollout-ready checked in. The route-verified check is missing.](demo-examples.png)

The picker finds 15 patterns across eight pipelines in the retained
demo reports. It starts with the selected pipeline and can show older
reports even if the chart shows five minutes. Close the picker
to return to your filters. **Inspect pipeline** takes you to the
selected report's pipeline instead.

To try a repair, [compare Kubernetes replicas](../../docs/incidents/config-reload.md#see-the-difference-in-the-dashboard)
or [run the live examples](walkthrough.md#run-the-application-examples)
against a temporary Nomarch process.

## Pick a symptom

A customer got the welcome email but can't invite teammates. In
**Workspace signup**, compare `owner-access` with `welcome-email`.
Only the email worker reported back from that pair. In the
[runnable signup](../../docs/use-cases.md#tenant-onboarding),
the same person owns Studio but has only viewer access in Garden.

Each link opens **Loss reports** for a single pipeline over one hour.
Select a service in **Most missed services**, then select a UUID.
Use **Inspect pipeline** to see the full list of workers and their
deadlines. A service's report count takes you back to matching UUIDs.
If you know when trouble started, [select an incomplete-ID bar](operations.md#open-the-reports-behind-a-spike)
to inspect all affected pipelines together.

| Situation | Follow this evidence |
| --- | --- |
| [SaaS onboarding](http://127.0.0.1:18082/#reports?pipeline=tenant-onboarding&range=1h) | `schema-ready` and `welcome-email` checked in. `owner-access` is missing. Check the identity worker and the resulting role binding. |
| [SaaS exports](http://127.0.0.1:18082/#reports?pipeline=saas-export&range=1h) | Compare an export missing just `downloadable` with one also missing `stored`. Start with the access probe for the first and the storage write for the second. |
| [Webhook consumers](http://127.0.0.1:18082/#reports?pipeline=webhook-delivery&range=1h) | A broker acknowledged publication but `effect-committed` never checked in. Find that delivery in the consumer log before retrying the business action. |
| [Catalog fan-out](http://127.0.0.1:18082/#reports?pipeline=catalog-change&range=1h) | Select `search-visible` to isolate stale search results. Switch to `cache-invalidated` to see a separate set of product revisions. |
| [CI/CD release](http://127.0.0.1:18082/#reports?pipeline=release-candidate&range=1h) | When a smoke test is missing, check whether `published` arrived for the same candidate. A signed build can still be absent from the registry. |
| [GitHub Actions](http://127.0.0.1:18082/#reports?pipeline=github-checks&range=1h) | Select `python-passed`. Some reports also lack `rust-passed`. Look up one workflow attempt and check each job and its reporting step. |
| [Kubernetes rollout](http://127.0.0.1:18082/#reports?pipeline=k8s-rollout&range=1h) | `rollout-ready` with no `route-verified` points to the version probe. Compare its response with the intended build and check where the Service routed it. |
| [Scheduled backup](http://127.0.0.1:18082/#reports?pipeline=scheduled-backup&range=1h) | A missing `restore-verified` can mean the verification job failed. If `job-complete` is also missing, first check whether the backup Job ran. |

## Are slow webhook requests spending their time in Nomarch?

Open [webhook delivery](http://127.0.0.1:18082/#pipelines?pipeline=webhook-delivery&table=batches)
and choose **Time breakdown**. Compare the share over **1 ms** with
the share over **5 ms**. In the demo most batches that cross 1 ms
finish by 5 ms. A slow end-to-end delivery could still be waiting for
a sender to flush, a queue to drain or the consumer to commit its work.
Check [batch size over time](operations.md#see-when-batches-shrink),
the sender's acknowledgement times and the missing service for the
affected UUID before changing the batch limit.

For an example with timestamps from the application, run
[`make encore`](../../docs/encore/README.md#trace-one-tap-through-nomarch).
Two taps miss the same checks on the concert screen. Look up their
UUIDs to see which one caught up before the log ended.

## When a Kubernetes Service routes a signup to two pods

Suppose the identity worker logged a successful check-in but the first
Nomarch pod still lists `owner-access` as missing. Check the second pod's
log for the same pipeline and UUID. If that pod saw only the owner grant,
the signup reached two separate trackers. Make sure all workers use the
same destination for that attempt before resending anything.

Try the [two-instance walkthrough](walkthrough.md#compare-two-nomarch-instances)
outside demo mode. It runs locally without a cluster and includes a
second signup where the owner grant really was missing.

## Check a CI/CD release

Select the `release-candidate` pipeline and choose **Combinations**.
Compare two ways a deployment can stall.

- **published + smoke-passed**. Start with the registry. Did it accept
  the signed package, and did the publishing job report that UUID?
- **smoke-passed** alone. Find the published version and inspect what
  the test downloaded. The [ZIP example](../../docs/use-cases.md#release-candidate)
  checks a build with the correct digest but a missing stylesheet.

Select an event and open **Service map** to confirm which earlier
check-ins reached Nomarch before the deadline.

Now select `k8s-rollout`. Choose a loss and **Look up this UUID**.
The demo shows two earlier passes for that release. First the GitHub
Actions suites passed, then the package passed its smoke test. Expand
the rollout's **Observed mask** to see how far it got. The earlier
passes still count even when the route check is missing.

Try the [four-attempt walkthrough](walkthrough.md#follow-four-release-attempts)
to look up a successful deployment too. The demo only generates UUID
histories for its retained losses.

## Trace an export on the service map

1. Open [SaaS exports](http://127.0.0.1:18082/#reports?pipeline=saas-export&range=1h).
   Pick a UUID missing both `stored` and `downloadable`, then open
   **Service map**. The rendering worker reported success. The storage
   worker never checked in, so start with the object write.
2. Select `stored` on the map. Its parent is `rendered`. The probe
   and the optional notification worker are both children. A notification
   can be **Unseen** without causing a loss.
3. Close the map and report. Pick an export missing only `downloadable`.
   This time the storage check-in arrived. Look up the download route,
   returned bytes and permissions for that UUID.

![An export's map shows successful acceptance and rendering, two missing required check-ins, and one unseen optional notification.](service-map.png)

The [runnable export example](../../docs/use-cases.md#saas-export)
shows how a download can return HTTP 200 with the wrong month's CSV.
The probe verifies the contents before reporting success.

For a similar check after a Kubernetes Job, try the
[backup example](../../docs/use-cases.md#scheduled-backup).
Both databases pass their integrity checks. One backup leaves behind the
attachment that the app needs to open the note.

## Read one GitHub Actions report

```mermaid
flowchart LR
    A["started · bit 0"] --> B["rust-passed · bit 1"]
    A --> C["python-passed · bit 2"]
    B --> D["Seen"]
    C -.-> E["Missing at expiry"]
```

Open **Service map** from a report to see the two jobs for that UUID.
The rightmost bit is the first service. A mask ending in `011` means Rust reported
success and Python did not. A mask ending in `001` means neither
test reported success. Both events match the `python-passed` filter.

![A generated GitHub Actions example shows missing job counts and the UUIDs that match python-passed.](checks.png)

In the screenshot, 10 reports name Rust and 9 name Python. Switch to
**Combinations** to see how those counts fit into 14 reports.

| Missing check-ins | Reports | What to check first |
| --- | ---: | --- |
| `rust-passed` alone | 5 | The Rust job and its reporting step |
| `python-passed` alone | 4 | The Python job and its reporting step |
| `rust-passed + python-passed` | 5 | A cancelled run, a shared runner problem or an unreachable Nomarch instance |

![The exact combination filter selects the five GitHub Actions attempts missing both check-ins.](combinations.png)

Select the pair to see only the five attempts missing both jobs. Switch
back to **Services** and select `python-passed` to see all nine attempts
missing Python. Demo counts change over time.

The [example workflow](../../examples/use-cases/github-actions.yml)
writes the UUID, run ID, attempt number and start check-in outcome to
the run summary. Search for that UUID here. A partial rerun can inherit
the first attempt's UUID, so the workflow skips those check-ins.
Rerun all jobs to track a fresh attempt.

Check the test outcome and the HTTP response for each check-in.
A missing observation alone cannot distinguish a failing test from
a reporting failure. The [server examples](../../docs/use-cases.md)
include the matching service order, a GitHub Actions workflow and a
loopback simulator that sends real HTTP requests.
