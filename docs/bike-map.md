# Four successful Jobs. Two fresh bike counts.

[Docs](README.md) · [Replay the hour](../examples/bike-map/run.py) · [Check a Job list](#check-a-saved-job-list) · [Nomarch configuration](../examples/bike-map/config.json)

At 08:45 the map at Pier station still says three bikes are available.
Your Kubernetes CronJob should refresh the count every 15 minutes.
You see four successful Jobs in the last hour. **Which updates actually
happened?**

| Scheduled time, UTC | Completed Jobs | Samples in their map files | Fresh update for this slot? |
| --- | ---: | --- | --- |
| 08:00 | 1 | Six bikes at 08:00 | Yes |
| 08:15 | 0 | No matching Job | No |
| 08:30 | 2 | Six bikes at 08:00 and three at 08:30 | Yes, from the second Job |
| 08:45 | 1 | Three bikes at **08:30** | No |

The duplicate and the gap cancel out in a count of Jobs. At 08:45 even
the number of bikes might be right. You have no new observation to
support it.

## Replay the hour

From the repository root, use stable Rust, Python 3.9+ and Make.

```sh
make bike-map
```

The example reads a [plan](../examples/bike-map/plan.json), a synthetic
[Kubernetes Job list](../examples/bike-map/jobs.json) and four
[station samples](../examples/bike-map/maps.json). It starts Nomarch and
an HTTP server on free loopback ports. No cluster, credentials or
`kubectl` needed. It compresses the hour into one replay and shortens
both five-minute deadlines to two seconds. It checks all four fetched
samples, eight UUIDs and their reports before cleaning up.

Read the first table in the output. The scheduled rows have **slot
UUIDs**. The indented rows have a different **Job UUID** for each
execution. Search for a UUID in the report lines below the table.

- All four `bike-job` reports end in `11`. Each Job existed and reached
  `Complete`. There is no Job UUID at 08:15, so these checks alone
  could never report that gap.
- The `bike-slot` report for 08:15 ends in `001`. Only `due` arrived.
  Nomarch lists `job-seen` and `fresh-map` as missing.
- The 08:45 slot ends in `011`. A Job ran, but it returned an earlier
  sample. Start with the data source and the map writer.
- The 08:00 and 08:30 slots both end in `111`. At least one completed
  Job supplied a matching map for each time.

## Give the schedule its own observer

```mermaid
flowchart TD
    S["08:30 is due"] --> U["One slot UUID"]
    U --> A["Job 2 completes"]
    U --> B["Job 3 completes"]
    A --> C["Map records 08:00"]
    B --> D["Map records 08:30"]
    C --> E["Stale · skip fresh-map"]
    D --> F["Report fresh-map for 08:30"]
```

Start the `bike-slot` timer **outside** the Job. Have an independent
observer save the slot and UUID and report `due` as each slot arrives.
If nothing checks in, Nomarch has no timer. Monitor that observer too.

Use a separate UUID for each execution in `bike-job`. Keep the link from
the Job UID to both UUIDs in your application. When more than one Job
matches, report `job-seen` with the same slot UUID. One matching Job
can satisfy the slot, but it must supply **both** pieces of evidence.

1. That Job reached the [terminal condition `Complete`](https://kubernetes.io/docs/concepts/workloads/controllers/job/#terminal-job-conditions).
2. Its own file has the same Job UID, the correct station and scheduled
   sample time, and a nonnegative integer count. Zero bikes is valid.

The [probe](../examples/bike-map/run.py) combines those checks before it
sends `fresh-map`. Putting independent `complete` and `current` bits on a
shared slot could mix one finished Job with another Job's unfinished work.

The example checks a file per execution. If riders read through a cache,
add a [check at the display](incidents/room-change.md) or fetch the same
URL the map uses. Track the selected version to catch a late writer
replacing a good update.

## Check a saved Job list

You can use the [snapshot checker](../examples/bike-map/audit.py) with
Python alone. It reads JSON and prints the number of Jobs and terminal
successes for each planned time. It sends no check-ins and never contacts
a cluster.

```sh
cd examples/bike-map
python3 -B audit.py plan.json jobs.json
```

```text
Scheduled UTC         Jobs  Complete
2026-06-08T08:00:00Z     1         1
2026-06-08T08:15:00Z     0         0
2026-06-08T08:30:00Z     2         2
2026-06-08T08:45:00Z     1         1
4 Jobs match 3 of 4 planned slots.
```

For your own data, work in a private directory outside this checkout.
Use these steps with Kubernetes 1.32 or later.

1. Copy the structure of [`plan.json`](../examples/bike-map/plan.json).
   Enter the namespace, CronJob name and its `metadata.uid`. Recreating
   a CronJob under the same name changes the UID. Use the UID that owned
   the Jobs during the interval in question. The checker matches the
   [controlling owner reference](https://kubernetes.io/docs/concepts/overview/working-with-objects/owners-dependents/).
2. List the expected minutes explicitly. Use `2026-06-08T08:15:00Z`
   or an equivalent offset such as `2026-06-08T10:15:00+02:00`. Account
   for the [schedule's time zone](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/#time-zones)
   and intentional suspensions. Deriving the list from observed Jobs
   would hide the gap you want to find.
3. Use a complete, retained [Job list](https://kubernetes.io/docs/reference/kubernetes-api/workload-resources/job-v1/#JobList).
   The checker accepts `kubectl get jobs -o json` output or a typed
   `batch/v1` JobList. It reads the [original scheduled timestamp](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/#job-creation)
   on each matching Job. It will reject an absent timestamp instead of
   guessing from when the Job started.

To check a snapshot without saving a full copy of the Job specifications,
run the following from the repository root with your own context, namespace
and plan path. [`kubectl get`](https://kubernetes.io/docs/reference/kubectl/generated/kubectl_get/)
reads the Jobs. Only the local checker reads the result.

```sh
kubectl --context "${CONTEXT:?choose a context}" -n "${NAMESPACE:?choose a namespace}" get jobs -o json |
  python3 -B examples/bike-map/audit.py "${PLAN:?set a plan path}" - --strict
```

The default command prints a table and exits successfully for a readable
snapshot, including gaps. `--strict` returns 1 if any slot has zero Jobs,
multiple Jobs or a single Job without `Complete`. It returns 2 for
unusable input such as a partial page. Use strict mode only when one
successful Job per slot is the rule. It cannot check the map contents.

**No match in a snapshot is a lead.** The default [CronJob history limit](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/#jobs-history-limits)
keeps just three successful Jobs. A live list can lose earlier entries
even during this four-slot example. Check retention, the controller UID
and late starts before deciding a Job never ran. A live observer can
record each execution while it is still visible.

For a different final check, [restore a scheduled backup](use-cases.md#scheduled-backup)
and verify that the application can open its attachments.
