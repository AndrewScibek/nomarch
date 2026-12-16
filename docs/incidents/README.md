# Reproduce a missed step, then fix it

[Docs](../README.md) · [Application examples](../use-cases.md) · [Open the dashboard](../../ui/docs/walkthrough.md#investigate-an-incident)

Three meetings move. Three reminders are waiting. Would you tell the
customers everything went well?

**[Explore the recordings](explore.html)** without installing anything.
Open `docs/incidents/explore.html` in a browser. On GitHub,
[download the raw file](https://docs.github.com/en/repositories/working-with-files/using-files/viewing-and-understanding-files)
first. The page works offline and contains only synthetic examples.

Start with **Meeting reminders**. Select **Launch**, then **After repair**.
The pending jobs change from none to one. Open **UUID and observed mask**
to see which bit changed. Each recording comes from a separate run.

[![Offline guide showing three calendar edits and the two reminders queued for Design.](explore.png)](explore.html)

## Watch a late reply undo an update

Try the separate [live room change](room-change.md) with `make room-change`.
Both conference screens receive the new room, but only one still displays
it a second later. Look up one UUID to compare delivery and display,
then try the revision check. This example runs in your browser against
a temporary Nomarch process.

## Pick a recorded incident

| What looks fine? | What would you check? | Give a UUID to each… |
| --- | --- | --- |
| [Three meetings, three reminders](meeting-moved.md) | Did the old reminder go away **and** the new one appear? | Calendar edit |
| [Two boxes, two imported scans](split-shipment.md) | Did the importer read the scan for the speakers? | Box on the packing list |
| [Seven passes for seven CI tests](ci-shards.md) | Did the Exports job repeat the Catalog tests? | Job in a workflow attempt |
| [Three ready Kubernetes Pods](config-reload.md) | Which replicas serve the new film title? | Configuration change on one Pod |
| [Every hourly import committed](repeated-hour.md) | Did both occurrences of 01:00 survive in the report? | Hour in a source feed |
| [The podcast downloaded intact](podcast-mix.md) | Does the guest segment still have a signal in mono? | Clip in a release |

## Try one

From the repository root, use stable Rust and Python 3.9+ with SQLite.

```sh
cargo build --release --locked
python3 -B examples/use-cases/incidents.py meeting-moved
python3 -B examples/use-cases/incidents.py meeting-moved --fixed
```

The terminal pairs application evidence with each UUID and its verified
Nomarch result. Compare the **names** across runs. Every run gets a fresh
server and new UUIDs. In a real application, a retry of the same attempt
keeps its original UUID.

Use `--list` to see the choices. Omit the names to run every incident,
or pass several names in one command. To open the results in the
[dashboard](../../ui/docs/walkthrough.md#investigate-an-incident), use
`make incidents` with Go 1.23+ and Make. Press Ctrl+C to stop it.

## Which check would catch it?

| The question behind an incident | Where to put the last check |
| --- | --- |
| Did a scheduled job **ever start**? | [Track expected times independently](../bike-map.md) so an absent Job leaves a gap. |
| Does **every recipient** need this step? | [Choose a pipeline per subscription](../announcements.md) when only some teams expect chat. |
| Did a change **remove the old state**? | [Read the earlier revision's scheduled jobs](meeting-moved.md#try-the-repair) after committing the edit. |
| Did **every item** reach the next system? | Compare against an [independent packing list](split-shipment.md#where-else-this-happens) or [test plan](ci-shards.md#why-keep-a-separate-record-in-nomarch). |
| Did a later write **undo earlier work**? | Query the [published dataset after the last write](repeated-hour.md#apply-it-to-an-analytics-job). |
| Can someone **use the result**? | [Probe the running replica](config-reload.md#adapt-the-checks-to-kubernetes) or [decode the downloaded file](podcast-mix.md#what-the-producer-learns). |

## What the example checks

The [runner](../../examples/use-cases/incidents.py) copies
[the selected pipelines](../../examples/use-cases/incidents.json) into
a temporary directory. It shortens each deadline to two seconds, waits
for startup suppression to end, then sends real HTTP requests to its
own loopback server. It never uses `NOMARCH_URL`. Both versions exit
successfully only when the UUIDs, service masks and missing names match
the expected outcomes. A deliberate loss is a passing test of detection.

## Adapt it to your application

Use the [offline check builder](../check-builder/README.md) to change
the checks in these six cases. It includes ten other starting points
and can export a configuration and a replay command.

1. Finish this sentence. “Once we see **this particular item**, within
   **this long** we expect to see **these results**.” Choose the smallest
   item you might need to recover.
2. Record the UUID where the item becomes expected. A worker that never
   runs cannot start its own timer. Keep a way to map a UUID back to the
   item in your application.
3. Have each worker report the result it can verify. Keep names, customer
   data and business records out of the check-in. The labels you see in
   the terminal come from the example application.
4. Try a known failure and a healthy item together. Check
   [rejected batches and startup suppression](../operations.md#metrics)
   before interpreting a quiet dashboard.

Prefer a direct database constraint when a single transaction can enforce
the whole rule. Nomarch is most useful when independent services can each
finish their own work while an individual item still goes missing.

## Verify the recordings

With the server built, run this from the repository root.

```sh
python3 -B docs/incidents/check-explorer.py
```

The [check](check-explorer.py) reruns the incidents and their repairs.
It verifies the server log on both runs and compares the recorded service
order, item labels, masks and application evidence. The UUIDs must be
valid and distinct. They change on each run.

When changing an example, pass `--record` to replace the embedded
recordings with new verified runs. Review the descriptions and the
screenshot alongside the new data. This command uses the built example
server and synthetic fixtures only.
