# Nomarch Stats

See the same counts as [Nomarch UI](../ui/README.md) in a terminal.
A release engineer can check whether the build, publication and rollout
pipelines saw a loss during the last five minutes. A CI job on the
dashboard host can save selected counters as JSON. Each invocation sends
one read to the dashboard and exits. It creates no events and starts no
additional collector.

## Try a failed workflow

At the repository root, run `make demo`. The demo builds the server,
dashboard and Stats with Rust and Go. The Python checks need Python 3.9+
with SQLite. The server and dashboard use temporary loopback ports.
Leave that terminal open.

In a second terminal at the repository root, copy the printed
`./stats/nomarch-stats -ui …` command and append
`-range 5m -pipeline github-checks`. In a fresh run the selected row
looks like this. The observed duration depends on when you ask.

```text
Pipeline         Observed  Tracked  Queued  Check-ins  Done  Incomplete  Suppressed  Full  Limit  Unavailable
"github-checks"  6.0s      0        0       6          1     1           0           0     0      0
```

Two workflows started. Rust passed on both. Python sent a retry for
one workflow, so it checked in twice for that same UUID. Six check-ins
can look like two successes until you match each check-in to its run.

```mermaid
flowchart LR
    A["Run A"] --> A1["Start, Rust, Python twice"]
    B["Run B"] --> B1["Start and Rust"]
    A1 --> C["1 completed ID"]
    B1 --> D["1 incomplete ID"]
    D --> E["Missing python-passed"]
```

Open **Loss reports** in the printed dashboard URL and select
`github-checks`. The missing worker for run B is `python-passed`.
Use its UUID to [find the workflow attempt](../docs/use-cases.md#match-the-uuid-to-a-workflow-attempt).
The demo uses synthetic runs. Ctrl+C in the first terminal stops both
processes and clears their temporary files.

## Connect an existing dashboard

Use `make stats` at the repository root with Go. For a manual build run
`(cd stats && go build -trimpath -o nomarch-stats .)`. These commands
use a dashboard already running at `http://127.0.0.1:18082`.

```sh
./stats/nomarch-stats
./stats/nomarch-stats -range 1h -pipeline tenant-onboarding
./stats/nomarch-stats -range 5m -pipeline k8s-rollout -json
```

| Flag | Default | Meaning |
| --- | --- | --- |
| `-ui` | `http://127.0.0.1:18082` | Local HTTP or HTTPS dashboard base URL. Use the port printed by the UI. Omit browser fragments, credentials and query strings. |
| `-pipeline` | All | An exact pipeline name. Quote it in the shell if it contains spaces. |
| `-range` | `15m` | Observation window of `5m`, `15m` or `1h` ending at the last good sample. |
| `-json` | Off | Print a single JSON document for a script or artifact. |
| `-timeout` | `5s` | Time budget for the dashboard request, including the response body. |

The UI listens on loopback. Run Stats on the same host or use a local
forward to the dashboard. The command accepts a loopback IP or `localhost`,
ignores HTTP proxies and rejects redirects. Point it at the **UI**.
The tracker serves a different API. Its `/metrics` endpoint is for
[Prometheus](../docs/grafana.md).

## Interpret a snapshot

- **Live** means the dashboard polls a running Nomarch process. This
  includes `make demo`, which sends synthetic events to a real server.
  **Demo** means the UI itself generates the data using `-demo`.
- **Observed** is the time covered by usable sample pairs. A dash means
  there is no usable pair. A zero means the count was measured. **All**
  uses intervals that are valid across every selected pipeline. After
  [a reset](../ui/docs/intervals.md#why-checking-the-middle-matters),
  individual rows can cover more time than **All**.
- **Tracked** and **Queued** are current gauges. The first includes
  completed IDs still occupying slots, the second counts waiting batches.
- **Check-ins** adds new IDs and updates, including retries. **Done**
  counts completed IDs. **Incomplete** counts reported losses.
  **Suppressed** counts incomplete expiries hidden during startup.
- **Full**, **Limit** and **Unavailable** count batches. Check the
  [reason for a refusal](../ui/docs/operations.md#explain-a-refused-batch)
  before retrying. A lost admission reply can leave the outcome uncertain.

## Keep a deployment snapshot

Use the exact pipeline and range you need. This example assumes the
dashboard uses the default local address. Run it with a shell that stops
on error so a failed read cannot be mistaken for an empty result.

```sh
set -e
snapshot=$(./stats/nomarch-stats -json -range 5m -pipeline k8s-rollout)
printf '%s\n' "$snapshot" > rollout.json
```

Use `at` (Unix milliseconds), `range` and `interval` (milliseconds),
`gaps` and `summary.seconds` to check coverage. `summary` contains the
selected totals, and `pipelines` contains only the requested rows.
For a first sample the gauges are available while interval counters
are `null`. The output omits log entries, service definitions and
Grafana links. It still contains pipeline names.

Exit status `0` means a snapshot was read. A snapshot with losses or
a gap can still be valid. Check `demo`, the timestamp, observed duration
and the counters before using it for a release decision. No traffic can
also mean the job never started. Verify that specific attempt separately.

Status `1` means the snapshot could not be read or written. Check
**Connection** for a failed poll or initial startup, and check the
pipeline name and URL. A failed poll never prints cached counts as
fresh data. Responses over 8 MiB are refused. Status `2` means invalid
arguments.

The command retains the [original MIT license](LICENSE).
