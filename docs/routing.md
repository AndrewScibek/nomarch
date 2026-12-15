# Keep a signup on one Nomarch instance

[Docs](README.md) · [SaaS onboarding](use-cases.md#tenant-onboarding) · [Runnable example](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/use-cases/routing.py)

The runnable files are in the [private examples checkout](README.md#run-the-examples).
Start the commands below in the `nomarch` directory.

A signup completes. The customer owns the new workspace. Every worker
gets HTTP 200 from Nomarch. A few minutes later, two loss reports point at the
same signup and each names a different missing step. Before you retry
provisioning, check **which process received each check-in**.

Every Nomarch process keeps its own live UUIDs in memory. All workers
reporting the same pipeline and attempt must agree on one process for
the whole tracking window.

![Splitting signup X leaves two incomplete masks. Grouping each worker's batch by UUID keeps A and C together on instance 0 and B and D together on instance 1.](diagrams/routing.svg)

## Reproduce it without a cluster

From the repository root, use a stable Rust toolchain and Python 3.9+.

```sh
cargo build --release --locked
python3 -B ../nomarch-examples/examples/use-cases/routing.py
```

The [example](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/use-cases/routing.py) starts two real Nomarch
processes on separate loopback ports. Each loads the onboarding config
with a two-second window. After startup suppression ends, the script
chooses the destinations explicitly. It verifies both logs and stops
both processes. It needs no Kubernetes credentials.

### One signup, two losses

Find the UUID ending in `0000` in both logs printed by the script.
The onboarding API, schema worker and mailer reached instance 0.
The identity worker reached instance 1.

| Process | Mask ends in | Missing required services |
| --- | --- | --- |
| Instance 0 | `1011` | `owner-access` |
| Instance 1 | `0100` | `workspace-created` and `schema-ready` |

The rightmost bit represents workspace creation. The highest of these
four bits represents the optional welcome email. The two masks together
contain all the bits. Neither tracker saw enough on its own. Adding
the two `nomarch_events_incomplete_total` counters counts two local
expiries for one business attempt.

### Four signups, four completions

The second test uses four fresh UUIDs. Each worker groups its own
observations by destination **before** making requests. Order and batch
boundaries can differ across workers.

| Worker | IDs ready to send | Instance 0 | Instance 1 |
| --- | --- | --- | --- |
| Workspace | A B C D | A C | B D |
| Schema | D C B A | C A | D B |
| Welcome email | A D B C | A C | D B |
| Owner access, first batch | B C | C | B |
| Owner access, second batch | D A A | A A | D |

The last row includes a retry of A. Both sightings go to instance 0.
Each process prints **two completions** with masks ending in `1111`.
The script checks each UUID, mask, missing list and destination.

## Choose a routing rule

Start with one instance if it has [enough capacity](capacity.md).
To distribute work, first consider giving each pipeline a designated
instance. For example, keep SaaS signups and exports on one instance
and send CI jobs to another. A request already names a single pipeline,
so clients can send each batch intact.

If a single pipeline needs several processes, choose a destination for
each new attempt and carry that assignment with the UUID. Alternatively,
use a fixed list of destinations and the same deterministic rule in every
sender. The `partition` function in the example uses this convention.

1. Encode the exact pipeline name as UTF-8, append one zero byte and
   then the UUID's 16 bytes in network order.
2. Take the first eight bytes of SHA-256 as an unsigned big-endian integer.
3. Divide by the number of destinations and use the remainder as a
   zero-based index. Group the UUIDs by that index, preserving duplicates.
4. Send one request per nonempty group and split large groups to stay
   within the [request limit](operations.md#responses). Retry only the
   groups that need another attempt, using their original destinations.

For `tenant-onboarding`, use these values to check another implementation.
Replace the final digit of `c5e283c4-0ff6-4a3f-98fb-000000000001` for B, C and D.

| Signup | Last digit | First eight digest bytes in hex | Two destinations | Three destinations |
| --- | ---: | --- | ---: | ---: |
| A | 1 | `c25183bce46d10c0` | 0 | 2 |
| B | 2 | `e8101d4b305bf309` | 1 | 2 |
| C | 3 | `4c954b575421a1a0` | 0 | 0 |
| D | 4 | `ea90fc6b59ad75b7` | 1 | 0 |

**Scaling changes the answer.** If you add a third instance between
A's creation and its access grant, the same formula moves A from 0 to 2.
Save the original assignment or carry a routing version with each job.
Use the new list only for new attempts. Keep the old destinations
available until their live windows and outstanding deliveries have drained.

## Apply this in Kubernetes

- A [Service](https://kubernetes.io/docs/concepts/services-networking/service/)
  can send different client connections to different Pods.
  [ClientIP affinity](https://kubernetes.io/docs/reference/networking/virtual-ips/#session-affinity)
  groups connections by client address. The signup API and identity
  worker can have different addresses even for one signup.
- For one tracker, keep one serving backend. Old and new Pods can
  overlap during a [rolling update](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/#rolling-update-deployment).
  Pause new work and drain active windows before replacing a process if
  you need uninterrupted tracking for those attempts.
- For several trackers, a [StatefulSet with a headless Service](https://kubernetes.io/docs/concepts/workloads/controllers/statefulset/#stable-network-id)
  gives each Pod a stable name. Route each group to its assigned Pod
  name. Replacing a Pod can restore its name while losing all in-memory
  state. A replacement starts with [startup suppression](operations.md#deadlines-and-retries).
- Scrape each process separately and retain its identity with the logs.
  In [Grafana](grafana.md), compare the same pipeline across instances.
  Search each process's logs for the affected UUID. Check restarts and
  the routing version before deciding which application worker to retry.

Keep the listener on a trusted network. Nomarch has no built-in
authentication or shared state between instances. Keep enough application
history to reconcile missing observations after a restart.
