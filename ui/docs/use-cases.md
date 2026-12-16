# Try the dashboard

From the repository root with Go 1.23+, run `(cd ui && go run . -demo)`.
Open [Nomarch UI](http://127.0.0.1:18082) and choose **Demo examples**.
These reports use generated data. Your current filters stay in place
when you close the dialog.

| Choose | Missing | First check |
| --- | --- | --- |
| [Workspace signup](../../docs/use-cases.md#tenant-onboarding) | `owner-access` | Check the user's role in this workspace. |
| [Webhook delivery](../../docs/use-cases.md#webhook-delivery) | `effect-committed` | Find the delivery ID in the ticket database before retrying. |
| [Release](../../docs/release-path.md) | `route-verified` | Compare the build ID on the public route with the release. |

## Follow a release

![The Release tab shows that the rollout is ready but the route check is missing.](demo-examples.png)

1. Choose **Release** → **Open loss report** → **Look up this UUID**.
2. Find the completed GitHub Actions and package checks. The gap is
   in the rollout. A ready Deployment can still serve the old build.
3. Press Escape twice to return to the three choices. Press Ctrl+C
   in the terminal when done.

To see a successful attempt too, [run the same release locally](walkthrough.md#follow-four-release-attempts).

## Read one GitHub Actions report

Open [GitHub Actions losses](http://127.0.0.1:18082/#reports?pipeline=github-checks&range=1h)
and choose **Combinations**. If both tests are missing, check for a
cancelled run or a shared runner problem. If just Python is missing,
inspect that job and its reporting step.

```mermaid
flowchart LR
    A["Workflow started"] --> B["Rust passed"]
    A -.-> C["Python result missing"]
```

[Live checks](walkthrough.md) · [Operator guide](operations.md)
