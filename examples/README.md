# Nomarch examples

These [examples](../docs/use-cases.md) pair a sender with a service
that can check the work it actually did. They include test configurations,
integration checks and [monitoring templates](monitoring).

## Start here

Run the commands below from the **repository root** with stable Rust
and Python 3.9+ with `sqlite3`.

```sh
cargo build --release --locked
python3 -B examples/use-cases/simulate.py
```

The simulator starts a disposable server on loopback and verifies the
UUIDs and service masks for eight scenarios. To use a different build,
pass `--binary /path/to/nomarch`. You can also run selected scenarios.

```sh
python3 -B examples/use-cases/simulate.py tenant-onboarding webhook-delivery github-checks
python3 -B examples/use-cases/release_path.py
python3 -B examples/use-cases/batching.py
python3 -B examples/use-cases/capacity.py
python3 -B examples/use-cases/outbox.py
python3 -B examples/use-cases/routing.py
```

The capacity exercise uses its own loopback server. With
`--monitor-seconds 60`, it holds a full rollout window on port 18081
for the [Grafana dashboard](monitoring/nomarch.json).
Open **Pipeline snapshot** to compare the three pipelines. The columns
depend on the settings that the server exposes.

Open the same scenarios in the [dashboard](../ui/docs/walkthrough.md)
to match a UUID with the stage that missed it.

## Reproduce an incident and test the fix

Build the server as above. Pick a case from the
[incident guide](../docs/incidents/README.md) or try these two together.

```sh
python3 -B examples/use-cases/incidents.py --list
python3 -B examples/use-cases/incidents.py meeting-moved split-shipment
python3 -B examples/use-cases/incidents.py meeting-moved split-shipment --fixed
```

The first run with both names finds three missed steps across five UUIDs.
The second run changes how the calendar updates its queue and how the
importer reads the next page of scans. All five complete. Run
`make incidents` with Go 1.23+ and Make to [inspect the reports](../ui/docs/walkthrough.md#investigate-an-incident)
for all cases in a temporary dashboard.

## Contents

| Directory or file | What it contains |
| --- | --- |
| [Duck race](duck-race) | Four-second configuration and a POSIX sender. |
| [Application scenarios](use-cases) | SaaS signups and downloads, microservices, CI/CD, GitHub Actions, Kubernetes and backup checks. |
| [Monitoring](monitoring) | Grafana dashboard, Prometheus scrape configuration and alert tests, and a glibc comparison wrapper. |
| [config.json](config.json) | Two pipelines used with [Nomarch Bench](../bench/README.md). |

The [workflow](use-cases/github-actions.yml) is an inactive
template. It checks the Rust server and Python examples at the same
revision. Follow the [GitHub Actions guide](../docs/use-cases.md#github-checks)
to use it with a trusted Nomarch endpoint.

The [rollout check](use-cases/k8s-rollout.sh) reads an existing
Deployment and probes an application URL when you explicitly run it.

## Check the examples

```sh
python3 -B -m unittest discover -s examples/use-cases
actionlint examples/use-cases/github-actions.yml
promtool check config examples/monitoring/prometheus.yml
promtool check rules examples/monitoring/alerts.yml
promtool test rules examples/monitoring/alerts.test.yml
```
