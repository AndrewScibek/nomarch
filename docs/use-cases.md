# Eight investigations to try in the demo

[Quick start](../README.md) · [Operator guide](operations.md) · [Connect a live server](walkthrough.md)

A customer got the welcome email but cannot access their workspace.
Find their signup under [tenant onboarding](http://127.0.0.1:18082/#reports?pipeline=tenant-onboarding).
Select any UUID and compare `owner-access` with `welcome-email`. Both
workers should report the same signup ID. Only one reported back.

The links on this page open a local dashboard. Start it from the
repository root with Go 1.23 or later.

```sh
go run . -demo
```

Check for the **Demo** badge. If the default port is busy, choose a
free loopback port with `-listen 127.0.0.1:0` and open the address
printed at startup. Use the pipeline menu to follow the same steps.
The demo generates an hour of visible history and keeps it moving.
It makes no requests to your applications, cluster or CI provider.

## Pick a symptom

Each link opens **Loss reports** for a single pipeline over one hour.
Select a service in **Most missed services**, then select a UUID.
Use **Inspect pipeline** to see the full list of workers and their
deadlines. A service's report count takes you back to matching UUIDs.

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

The [runnable export example](https://github.com/AndrewScibek/nomarch/blob/master/docs/use-cases.md#saas-export)
shows how a download can return HTTP 200 with the wrong month's CSV.
The probe verifies the contents before reporting success.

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

In the screenshot, 10 reports name Rust and 9 name Python. There are
only 14 incomplete events because 5 missed both jobs. Search for
`rust-passed` while the `python-passed` filter is
active to find the overlap. Clear the search to recover the full
filtered list. **Clear filter** removes the service constraint.

For a real workflow, keep the UUID alongside the run ID and attempt
number. Check the test outcome and the HTTP response for each check-in.
A missing observation alone cannot distinguish a failing test from
a reporting failure. The [server examples](https://github.com/AndrewScibek/nomarch/blob/master/docs/use-cases.md)
include the matching service order, a GitHub Actions workflow and a
loopback simulator that sends real HTTP requests.
