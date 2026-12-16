# The preview cleanup job passed. What happened to the namespace?

[Docs](README.md) · [Replay](../examples/preview-cleanup/run.py) · [Check saved responses](#check-saved-namespace-responses) · [Configuration](../examples/preview-cleanup/config.json)

Reviewers reopen a pull request and the preview link goes dark.
GitHub Actions says cleanup succeeded. A read of `review-75` returns
`404 NotFound`. Was that the right outcome?

It depends on which namespace should be there **now**. The original
namespace should be gone. A second namespace had already taken its name,
and reviewers still need that one. Track the old and expected Kubernetes
UIDs separately. Give the investigation its own Nomarch UUID.

```mermaid
flowchart TD
    A["Old preview closed"] --> B["Read the namespace by name"]
    B --> C["Confirmed NotFound"]
    C --> D["Review 71<br/>Name should be free"]
    C --> E["Review 75<br/>New UID expected"]
    D --> F["State check completes"]
    E --> G["Missing name-as-planned"]
```

## Investigate six closures

Start in the repository root with stable Rust, Go 1.23+, Make and
Python 3.9+. The example reads [job results](../examples/preview-cleanup/jobs.json)
and [synthetic API responses](../examples/preview-cleanup/responses.json).
It runs Nomarch and the UI on temporary loopback ports. It never calls
GitHub or a cluster and cannot remove a namespace.

```sh
make preview-cleanup
```

The terminal prints six UUIDs. Each appears in two pipelines.
`preview-workflow` asks if the cleanup job succeeded. `preview-state`
asks if an observer confirmed that the old UID is gone and the name
has the expected occupant. **Five jobs succeeded. Three namespace
checks passed.**

| Preview | Cleanup job | State at the time of the read | What to do next |
| --- | --- | --- | --- |
| `review-71` | Succeeded | Name free as planned | No follow-up on this namespace. |
| `review-72` | Succeeded | Old UID still terminating | Check the pending work and finalizers. |
| `review-73` | Canceled | Name free as planned | Inspect why the job stopped. The snapshot alone cannot tell who cleaned up. |
| `review-74` | Succeeded | New UID active as planned | Leave the reopened preview alone. |
| `review-75` | Succeeded | Expected replacement absent | Check creation and cleanup histories for both UIDs. |
| `review-76` | Succeeded | Observer received HTTP 403 | Restore a trusted view of the namespace before drawing conclusions. |

1. Open **Loss reports**. In **Services**, select `name-as-planned`.
   It appears in three reports. They need three different responses.
2. Switch to **Combinations**. Choose the tile that lists just
   `name-as-planned`. The only row left is `review-75`. Open the UUID
   and choose **Look up this UUID**. The job completed, the old UID was
   gone and only the replacement check was missing.
3. Paste the UUID for `review-73` from the terminal and press Enter.
   This time the job is incomplete and the namespace check completed.
   A retry based solely on the job status would miss that distinction.
4. Press Ctrl+C in the terminal to stop both processes and clear their
   temporary files.

![Four combinations distinguish an unreadable namespace, a terminating old UID, an absent replacement and a canceled cleanup job.](images/preview-cleanup.png)

For terminal output alone, run `cargo build --release --locked` and
`python3 -B examples/preview-cleanup/run.py`. The replay verifies all
12 reports and exits successfully when it reproduces the example.

## Check saved namespace responses

The [read-only checker](../examples/preview-cleanup/audit.py) runs on
Python alone. It evaluates the namespace evidence independently of the
job results. The supplied fixture deliberately exits with **2** because
one read was forbidden.

```sh
python3 -B examples/preview-cleanup/audit.py \
  examples/preview-cleanup/plan.json examples/preview-cleanup/responses.json
```

| Exit | Meaning |
| ---: | --- |
| 0 | Every planned name is free or has its expected active replacement. |
| 1 | All reads were conclusive and at least one state differs from the plan. |
| 2 | Some evidence is unknown or the input is invalid. Read the individual findings for confirmed mismatches as well. |

To try your own saved data, copy the two files outside the repository.

- In [`plan.json`](../examples/preview-cleanup/plan.json), set `cluster`
  to a stable cluster alias and `not_before` to the earliest acceptable
  observation time. Under `previews`, give each name its `retire_uid`.
  Set `replacement_uid` to `null` if the name should be free, or to the
  UID from the replacement's creation record. Use distinct canonical
  lowercase UUIDs. A name or a PR number alone cannot identify a specific
  [Kubernetes object](https://kubernetes.io/docs/concepts/overview/working-with-objects/names/#uids).
- In [`responses.json`](../examples/preview-cleanup/responses.json),
  use the same `cluster` and an `observed_at` timestamp. Use UTC whole
  seconds, for example `2026-04-02T12:06:00Z`. Include only reads made
  after the planned state was due. Under `responses`, store the `http`
  code and JSON `body` for a [named Namespace GET](https://kubernetes.io/docs/reference/kubernetes-api/core/namespace-v1/)
  under its namespace name.
- A successful read must identify that Namespace, its UID and its phase.
  A replacement must be `Active` with no deletion timestamp. A 404 must
  carry a Kubernetes [Status](https://kubernetes.io/docs/reference/kubernetes-api/definitions/status-v1-meta/)
  naming that core `namespaces` resource and object, with `Failure`,
  `NotFound` and code 404. A filtered list, missing response or generic
  proxy error cannot establish absence.

Use a trusted capture from one cluster. The checker compares the supplied
labels and times and cannot authenticate the capture. If a supplied
`creationTimestamp` falls after the observation, it reports an unknown
result. Check [server time](https://kubernetes.io/docs/reference/kubernetes-api/definitions/object-meta-v1-meta/)
and clock skew. Remove credentials and unrelated metadata before saving
responses. A namespace read says nothing about external DNS records,
cloud resources or whether the preview URL serves the intended build.
[Probe the route](use-cases.md#k8s-rollout) separately.

## Connect a real workflow

Use a trusted observer to record the close before the cleanup worker
runs. A job that never starts cannot announce its own absence. For a
workflow listening to [GitHub's `pull_request` event](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request),
include `closed` explicitly in `types`. Keep the namespace identity from
provisioning so a delayed worker can recognize a replacement.

Send `close-seen` to both pipelines with one fresh UUID per closure.
The workflow observer reports `job-succeeded` only on success.
The namespace observer reports `observed` after a conclusive read,
`old-uid-gone` when the original UID is absent, and `name-as-planned`
when the desired state holds. Kubernetes can accept deletion while
[finalizers](https://kubernetes.io/docs/concepts/overview/working-with-objects/finalizers/)
still keep the object around.

The two-second windows in the fixture cover a replay. Set live deadlines
to include queueing and reconciliation. Record the identity you expect
before each observation. If a new preview changes that expectation, give
the new check its own UUID. Nomarch records the first completion and
cannot retract it when the namespace changes later.
