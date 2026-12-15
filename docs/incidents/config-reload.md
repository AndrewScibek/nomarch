# Three ready Pods. Two posters for the wrong film.

[Incidents](README.md) · [Local poster service](../../examples/use-cases/config_reload.py) · [Configuration](../../examples/use-cases/incidents.json)

A cinema switches the advertised film from *Sunset* to *Moonrise*. All
three replicas pass the readiness check. Refreshing the lobby display
sometimes brings the old poster back. Which replica needs attention?

## Try the probes without a cluster

```sh
cargo build --release --locked
python3 -B examples/use-cases/incidents.py config-reload
```

The example models a mounted file with a temporary directory. It starts
a real loopback HTTP service for each probe, one at a time. Each service
loads *Sunset* into memory before the file change. Its `/ready` route
returns `ok` even if `/now-showing` still serves the previous title.

| Target | File on disk | HTTP response | Missing at expiry |
| --- | --- | --- | --- |
| `poster-a` | Moonrise | Moonrise | Nothing |
| `poster-b` | Sunset | Sunset | `file-current` and `process-current` |
| `poster-c` | Moonrise | Sunset | `process-current` |

Start with the **pair** of missing names. The two stale replicas need
different investigations.

```mermaid
flowchart TD
    Q["The running service still returns Sunset"]
    Q --> F{"What does its file contain?"}
    F -->|Sunset| B["poster-b · inspect the mount and update"]
    F -->|Moonrise| C["poster-c · inspect the reload path"]
    B --> T["Read the title back from the same replica"]
    C --> T
```

For `poster-b` the file never changed during the exercise. Reloading it
would still give the old title. For `poster-c` the file changed, but the
application kept the value it loaded at startup. The [repair](../../examples/use-cases/config_reload.py)
updates each file and reloads it before probing again.

```sh
python3 -B examples/use-cases/incidents.py config-reload --fixed
```

All three respond with *Moonrise*. The probe checks the response body,
so a successful HTTP status alone cannot mark a replica current.

## See the difference in the dashboard

With both binaries built, run this from the repository root.

```sh
python3 -B ui/checks/live.py --incidents --keep-open config-reload
```

1. Open the printed URL. **Most missed services** lists two misses for
   `process-current` and one for `file-current`. There are only two affected
   UUIDs. One replica missed both checks.
2. Choose **Combinations**. Select the combination containing both names.
   Compare the UUID with `poster-b` in the terminal.
3. Clear the filter and select the single `process-current` combination.
   Open the UUID for `poster-c`. Its `file-current` bit is set.
4. Press Ctrl+C to stop both local processes.

## Adapt the checks to Kubernetes

- At the start of a change, snapshot the intended replicas. Give each
  **configuration revision and Pod UID pair** a UUID and report `targeted`.
  Store that mapping in the rollout tool. A replacement Pod
  [can reuse the name with a different UID](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/).
  Record replacements separately when explaining missing checks.
- Report `ready` for the observed readiness condition. In this example
  readiness is required but covers only the health route. A probe for
  one replica needs to reach that replica. Repeated calls through one
  load-balanced address can all succeed on `poster-a`.
- Report `file-current` after the mounted data matches the target.
  [ConfigMap volume updates can take time](https://kubernetes.io/docs/concepts/configuration/configmap/#mounted-configmaps-are-updated-automatically).
  Environment variables need a new Pod to pick up changes, and a
  `subPath` mount does not receive these updates. Choose checks that
  fit the way the application consumes configuration.
- Report `process-current` after the application demonstrates the new
  behavior or returns the revision it actually loaded. Kubernetes
  [shows why the application must notice the change](https://kubernetes.io/docs/tutorials/configuration/updating-configuration-via-a-configmap/).
  Keep configuration contents and keys out of the check-ins.

The sample allows five minutes for the update. Base your own deadline
on the time it takes to deliver the file, reload it and probe every
target. A missing check-in can also mean a probe failed to report.
For a new container image, see the [rollout and route check](../use-cases.md#k8s-rollout).
