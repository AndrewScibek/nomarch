# Trace live check-ins from Nomarch to the dashboard

[Dashboard](../README.md) · [Operator guide](operations.md)

Start in `ui/` with stable Rust and Go 1.23 or later. The Python checks
use the [server](../../README.md) and [examples](../../examples/README.md)
in the same repository. To test another build, pass `--nomarch PATH`
for the directory containing `target/release/nomarch`. Use `--examples PATH`
for another checkout containing `examples/use-cases/`.

## Run the application examples

In a single terminal, build both binaries and run the
[live check](../checks/live.py). It uses Python 3.9+ with `sqlite3` and
the scenarios in [`examples/use-cases/`](../../examples/use-cases).

```sh
(cd .. && cargo build --release --locked)
go build -trimpath -o nomarch-ui .
python3 -B checks/live.py --keep-open github-checks k8s-rollout scheduled-backup
```

The check starts a fresh server and dashboard on two free loopback
ports. It copies the selected configuration, shortens the windows to
two seconds, and waits for a baseline sample and startup suppression.
The example workers send real HTTP requests using synthetic data. They
never contact GitHub, a cluster or an existing Nomarch instance.

Open the URL printed after verification. Each row in the terminal gives
you a UUID to paste into the search box on **Loss reports**.

| Pipeline | What you should see on the service map |
| --- | --- |
| `github-checks` | The run started and Rust passed. `python-passed` is missing. |
| `k8s-rollout` | The rollout became ready. The probe never reported `route-verified`. |
| `scheduled-backup` | The Job finished. The restore lacked an attachment and never reported `restore-verified`. |

For these three examples, **Overview** shows 18 observations,
3 completions and 3 incomplete events. Open **Pipelines** and find
**Event counts** to see 6 new IDs and 12 updates. The retries brought each
checkpoint's count to two without filling the other UUID's gap.
The run sends traffic once. If you leave the dashboard open for longer
than the selected time range, switch to a longer range to see it again.

Press Ctrl+C to stop both processes and remove the temporary files.
Omit `--keep-open` for an automated check. With no pipeline names,
`python3 -B checks/live.py` verifies all eight examples. It compares the
dashboard's service order, windows, limits, per-pipeline counters, UUIDs,
masks and missing names with the configured examples.

### Trigger a real capacity rejection

Run this from the same directory after building both binaries.

```sh
python3 -B checks/live.py --show-limit --keep-open github-checks
```

The temporary configuration allows two tracked IDs. The check sends
three new UUIDs together and verifies an HTTP 503 response with
`Retry-After: 1` and the event limit error. It then sends both regular
attempts. They fit because the server rejected the entire first batch.

Open the printed link. Switch to **Overview** and select **5m**.
Change **Throughput** to **Intake issues**. One bar shows the rejected
batch. Select it and check that the dialog shows `github-checks` with
one **ID limit reached**. No report file is needed to explain the 503.

<img src="limit.png" width="490" alt="The GitHub Actions example shows a single batch refused because the ID limit was reached.">

Close the dialog. Change the chart to **Incomplete IDs** and select the
nonzero bar. This UUID was admitted. It expired without `python-passed`.
The two bars count different events even if they fall in the same
ten-second interval.

Open **Pipelines**. Expect 2 new IDs, 4 updates, 1 completion,
1 incomplete ID and 1 batch under **ID limit reached**. The rejected
UUIDs have no reports because they never entered the tracker.

## Investigate an incident

For a browser example where you trigger the change yourself,
[move a workshop to Studio B](../../docs/incidents/room-change.md).
Compare a delivery completion with a display failure in **Look up UUID**.

The [incident examples](../../docs/incidents/README.md) print application
evidence beside each UUID. Use the dashboard to see what an operator can
learn from the check-ins alone. In `ui/`, after building both binaries, run

```sh
python3 -B checks/live.py --incidents --keep-open meeting-moved split-shipment
```

Open the printed URL. The terminal names five items. **Loss reports**
shows just three. Your UUIDs will differ from this run.

![Loss reports lists two calendar edits missing different reminder checks and one shipment missing a carrier scan.](meeting-and-shipment.png)

1. Paste the **Speakers** UUID into the search field. Select the row.
   The report shows `expected` and `packed` as **Seen**. Only `carrier-scan`
   is missing. Compare that with the [carrier's own rows](../../docs/incidents/split-shipment.md#read-the-next-page-by-hand).
2. Press Escape. Replace the search with the **Turntable** UUID. There's
   no loss for it. Choose **Look up UUID** to find the **Completed** line
   in the log. Expand **Observed mask** and check the final three bits,
   `111`.
3. Close the dialog and clear the search. Select `meeting-moved` in the
   pipeline menu. Match the two remaining UUIDs to **Design** and **Launch**
   in the terminal. [Which one has two reminders?](../../docs/incidents/meeting-moved.md)

Press Ctrl+C. Run the repaired versions in a fresh dashboard.

```sh
python3 -B checks/live.py --incidents --fixed --keep-open meeting-moved split-shipment
```

Open the **new** URL. The loss list is empty. Choose **Look up UUID**
and paste the **new** Speakers UUID to confirm completion. The check
compares every lookup with the server log, including successful attempts.
Press Ctrl+C to clean up. Omit `--keep-open` to run the checks and exit.

This exercise enables [UUID lookup](operations.md#look-up-a-uuid) for
its temporary log. In a normal live connection, lookup is off by default.

## Compare three tracking windows

Run the [capacity check](../checks/live.py) after building both binaries.

```sh
python3 -B checks/live.py --capacity --keep-open
```

The check starts the UI before sending traffic. This gives it a
baseline from which to count rejected batches. Open the printed link
within a minute. In [**Pipelines → Capacity**](operations.md#compare-id-capacity),
all three pipelines have four completed IDs and an empty queue.

1. **k8s-rollout** shows **At limit** and one refused batch. The test
   sent a fifth rollout and received HTTP 503. Repeating a check-in
   for an existing ID succeeded. Select **1 →** under **ID refusals**,
   then press Enter on the highlighted bar or choose **Latest issue**.
   The interval should name only `k8s-rollout` and show **ID limit
   reached · 1**. Close the dialog and go Back.
2. **tenant-onboarding** still has 33 free slots. Select its name to
   try a higher signup rate in **ID capacity**. Choose **All pipelines**
   to return to the table.
3. **github-checks** shows **Uncapped**. Its IDs still expire after
   five minutes. The percentage and free slot count have no value here.

The first window empties about 75 seconds after the original check-ins.
Onboarding follows at 90 seconds. Watch **Occupied** fall while the
ID refusal stays in range. The row can move as other pipelines become
fuller by comparison. Select the refusal again after expiry to find
the same incident, even with four free slots and no queued batches.

Older servers show **File** for settings read from the exercise
configuration. Press Ctrl+C to remove the
temporary files and stop both processes.

## Check the size of a batch

After building both binaries, run the webhook example from `ui/`.

```sh
python3 -B checks/live.py --batches --keep-open
```

Open the printed link. **Pipelines → Batches** shows 12 processed requests
and 36 check-ins. Each of the three services sends 12 observations in
batches of 4, 4, 1 and 3. The mean is three even though the sender can
wait for four.

![Live webhook run with 36 check-ins in 12 batches, 11 completions and one incomplete ID.](batches.png)

Open [Time breakdown](operations.md#count-batches-over-a-processing-time).
The row counts should add up to 12. Select a different threshold and
watch the dividing line move. The script checks those counts against
the server's histogram. Your machine determines which bands fill up.

Look at **Event counts**. There are 12 new IDs and 24 updates. The last
service retried the first alert instead of recording the twelfth. The
check-in count still looks right. **Loss reports** identifies the one
alert missing `effect-committed`. This is why a sender can be efficiently
batching work while an individual delivery still needs attention.

The displayed rates fall as the window includes more idle time. The mean
stays at three until the traffic moves out of range. Press Ctrl+C to stop
both processes and remove their temporary files.

## Find a missing preview

Try [`make preview-cleanup`](../../docs/preview-cleanup.md) from the
repository root. Under **Loss reports**, select `name-as-planned` in
**Services**. Three rows match. Switch to **Combinations** and select
`name-as-planned` by itself to find the one case where the observer
confirmed that the old namespace was gone and the replacement was
missing. Press Ctrl+C in the terminal when finished.

## Compare two search versions

Run [`make search-upgrade`](../../docs/search-upgrade.md) from the
repository root. Both versions pass three searches out of five. In
**Loss reports**, open the `search-candidate` row missing `no-extras`.
Choose **Look up this UUID** to see the same probe pass on the current
version. Search for the `accent` UUID from the terminal to see the
opposite result. Press Ctrl+C to stop the example.

## Follow four release attempts

If you have local Grafana and Prometheus binaries,
[start at the alert](../../docs/grafana-demo.md) and follow the dashboard
link to the loss reports. The steps below only need the server and UI.

Which attempt to ship v42 actually reached the application route?
After [building both binaries](#run-the-application-examples), run

```sh
python3 -B checks/release.py --keep-open
```

The [check](../checks/release.py) runs the server's
[release example](../../docs/release-path.md)
on temporary loopback ports. It downloads ZIP files, verifies their
contents and probes an HTTP route. It models the test, signing and
Kubernetes signals. No cluster or GitHub account is needed.

1. Open the printed URL. The dashboard starts on **Loss reports**
   filtered to `k8s-rollout`. Select the only UUID and choose
   **Look up this UUID**. You should see the third attempt below.
2. Expand **Observed mask** for the rollout. Both `applied` and
   `rollout-ready` arrived. The local route returned v41, so the
   probe withheld `route-verified`.
3. Replace the UUID with the fourth one from the terminal. Press Enter.
   All three stages completed. Close the dialogs. The original row
   is still there because the passing attempt has a different UUID.

<img src="uuid-lookup.png" width="490" alt="UUID lookup shows github-checks and release-candidate completed. The k8s-rollout stage lacks route-verified and its mask ends in 011.">

| Terminal UUID | GitHub checks | Published ZIP | Kubernetes rollout |
| --- | --- | --- | --- |
| Attempt 1 | Missing `python-passed` | Skipped | Skipped |
| Attempt 2 | Completed | Missing `smoke-passed` | Skipped |
| Attempt 3 | Completed | Completed | Missing `route-verified` |
| Attempt 4 | Completed | Completed | Completed |

The example knows which stages it skipped. The dashboard only shows
reports it can read. A missing row on its own cannot tell you whether
a stage ran. See [lookup limits](operations.md#look-up-a-uuid).

With **All pipelines** selected, the dashboard shows 9 new IDs and
18 updates from 27 check-ins. Each pipeline counts a UUID independently.
The six completions count individual stages. Only the fourth attempt
completed all three.

Press Ctrl+C to stop both processes. Omit `--keep-open` to run the
checks and exit. Pass `--nomarch PATH` for another server checkout.

## Compare two Nomarch instances

Two signups expired without `owner-access`. The identity worker says
it sent one of the grants. Which one should you investigate first?

From `ui/`, use the same binaries as above. This
[check](../checks/two_instances.py) starts two Nomarch processes and
one dashboard on temporary loopback ports. It uses two-second windows,
a temporary SQLite database for each signup example and the server's
[routing example](../../docs/routing.md).

```sh
(cd .. && cargo build --release --locked)
go build -trimpath -o nomarch-ui .
python3 -B checks/two_instances.py --keep-open
```

1. Open the printed link. **All** shows two signups missing the same
   service. **Overview** counts three completed and two incomplete IDs
   on the primary instance.
2. Choose **Both logs**. One row remains. Open the UUID starting with
   `c5e283c4`. The last four bits of the primary mask are `1011`.
   The second instance recorded `0100`, the bit for `owner-access`.
   The worker did report the grant, but each process saw only part of
   the signup. Check the addresses the workers used for this UUID.
3. Return to **All** and open the other row. It has no second report.
   In this example, the signup code read back Garden's membership and
   found a viewer where it expected an owner. Check the stored role
   before retrying a grant.

![Two signups lack owner access in the primary log. One UUID has a Both logs badge.](two-logs.png)

<img src="matching-uuid.png" width="470" alt="The primary log lacks owner access. The second lacks workspace creation and schema readiness. Bit 2 appears only in the second mask.">

The example deliberately routes one signup across two processes.
For a real incident, confirm the UUID refers to the same attempt,
both instances used the same service order and the files came from
different processes. The UI keeps the two reports separate. It never
credits a completion to either instance.

Press Ctrl+C to stop all three processes and remove the temporary
files. Omit `--keep-open` to run the verification once. Pass
`--nomarch PATH` if the server checkout is elsewhere. To inspect your
own files, see [Compare loss reports](operations.md#compare-loss-reports).

## Follow the duck race by hand

To see how the pieces connect, use three terminals, a POSIX shell and
curl. Start each terminal at `ui/`. Three checkpoints
each report two observations, but the finish sensor reports the same
UUID twice.

### 1. Start Nomarch

Build the server and give it a new, private directory for this run.
The command prints the temporary path. Keep this terminal open.

```sh
(cd .. && cargo build --release --locked)
server="$(pwd)/../target/release/nomarch"
run=$(mktemp -d)
cp ../examples/duck-race/config.json "$run/config.json"
echo "$run"
cd "$run"
NOMARCH_BIND=127.0.0.1:18080 "$server" >nomarch.log
```

### 2. Start the dashboard

In another terminal, set `run` to the path printed above. The UI will
sample every two seconds. Wait until **Connection** shows a valid sample
before sending events. The first sample establishes the counter baseline.

```sh
run=/replace/with/the/printed/path
go build -trimpath -o nomarch-ui .
./nomarch-ui -nomarch http://127.0.0.1:18080 \
  -interval 2s -config "$run/config.json" -reports "$run/nomarch.log"
```

Open [the five-minute view](http://127.0.0.1:18082/#overview?range=5m).
This is live mode. A new chart has only a few seconds of data.

### 3. Run the race

In the third terminal, run the duck race sender.

```sh
../examples/duck-race/send.sh
```

The script waits out the four-second startup window. After the next
sample, select `duck-race` and check the numbers.

| What you see | Why |
| --- | --- |
| 2 new IDs and 4 updates | Ada and Bo both pass the pond and bridge. Ada checks in twice at the finish. |
| 1 completion | Ada reached every required checkpoint. The duplicate leaves the mask unchanged. |
| 1 incomplete ID | Bo's UUID ends in `000b`. Its report names `finish` and its last four mask bits are `0011`. |
| 2 expiries and 0 tracked IDs | Both IDs stay in memory to absorb duplicates until their deadlines. |

Open **Loss reports** and search for `finish`. Open Bo's UUID to see the
two observations. The photo service is optional. You can copy the UUID
and look it up in the log.

Open **Connection** and look for **Since Nomarch started**. On this
fresh server, the counts should match the race. Restart just the UI
without `-reports`. The totals now appear on **Overview** even before
the first rate is available. Once there are two good samples, the chart
shows no new check-ins until you send another race.

## Check the dashboard

- Change the range and sort by **Incomplete**. Check that selecting a
  pipeline updates the plot, totals and recent losses.
- Pause updates in one tab. A second tab should keep receiving new samples.
  Resume and use the arrow keys on the chart to inspect a point.
- Stop Nomarch with Ctrl+C. Leave the dashboard running for one sample
  interval. It should display the last good sample with a connection
  warning. Restart the server to see the gap in the chart.
- Stop the UI with Ctrl+C when done. The temporary directory contains the
  copied configuration and the example log. It can be removed after inspection.

For a larger synthetic example, run `./nomarch-ui -demo`. Follow the
[SaaS and infrastructure examples](use-cases.md) to investigate a
specific service.
The following image shows one report in demo mode.

<img src="report.png" width="390" alt="A catalog-change loss report shows which catalog workers checked in, which required worker missed the event and the optional analytics bit.">
