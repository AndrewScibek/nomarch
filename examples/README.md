# Nomarch examples

These [examples](../docs/use-cases.md) pair a sender with a service
that can check the work it actually did. They include test configurations,
integration checks and [monitoring templates](monitoring).

## Find an example

From the repository root, use `make examples` or `python3 -B examples/find.py`
to list the questions. Add a name or search terms to get a guide, an
expected result and commands you can run. The [finder](find.py) needs
only Python 3.9+. It prints instructions and leaves the choice of what to run up to you.

```sh
python3 -B examples/find.py webhook retries
python3 -B examples/find.py --no-build gha
python3 -B examples/find.py --dashboard k8s
```

| What you have | Where to start |
| --- | --- |
| A browser | [Design a check](../docs/check-builder/index.html), [compare six incidents](../docs/incidents/explore.html) or [change the time a poll displays its result](../docs/encore/index.html). Use **Download raw file** on GitHub, then open it locally. |
| Python | [Read a concert log](../docs/encore/README.md#try-a-saved-log), [compare a Kubernetes Job list with a schedule](../docs/bike-map.md) or [check preview cleanup](../docs/preview-cleanup.md#check-saved-namespace-responses). The sample preview audit exits with 2 because one read was forbidden. |
| Go | [Investigate 15 symptoms](../ui/docs/use-cases.md) in a dashboard with generated data. |
| A Rust toolchain and Python | [Send check-ins to a temporary server](#start-here). Look up a specific example with `python3 -B examples/find.py tenant-onboarding`. |

Use `--no-build` for the browser and Python options or `--dashboard` for
runs with Nomarch UI. Each word narrows the results. `gha` means GitHub
Actions and `k8s` means Kubernetes. An exact name such as `release-path`
selects just that example. No matches gives exit status 1.

## Start here

To try the rules in a browser, open the [offline check builder](../docs/check-builder/README.md).
It includes 16 editable examples. Select a bit in the report to see
what the corresponding service should verify.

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

To skip or repeat individual check-ins, choose a pipeline with
[`try_checks.py`](use-cases/try_checks.py). This command simulates a
second schema check while the owner role goes missing.

```sh
python3 -B examples/use-cases/try_checks.py --pipeline tenant-onboarding --repeat schema-ready --skip owner-access
```

The capacity exercise uses its own loopback server. With
`--monitor-seconds 60`, it holds a full rollout window on port 18081
for the [Grafana dashboard](monitoring/nomarch.json).
Open **Pipeline snapshot** to compare the three pipelines. The columns
depend on the settings that the server exposes.

Open the same scenarios in the [dashboard](../ui/docs/walkthrough.md)
to match a UUID with the stage that missed it.

## Find the late taps in a concert poll

Use the [offline poll](../docs/encore/README.md) to move the time
the band sees the score. Keep voting closed. Run `make encore` to
compare six taps across two Nomarch pipelines in the dashboard.
Or [read a saved log](../docs/encore/README.md#try-a-saved-log)
with Python alone.

```sh
python3 -B examples/encore/audit.py --wait-ms 251
```

## Compare two versions of search

Run [`make search-upgrade`](../docs/search-upgrade.md) to find the query
that regressed while the overall pass rate stayed flat. You can also
[replay saved results](../docs/search-upgrade.md#try-saved-results-from-your-own-service)
and require every candidate query to pass in CI.

## Investigate a release alert

With local Grafana and Prometheus binaries, run [`make grafana-demo`](../docs/grafana-demo.md).
Compare the third attempt to ship v42 with the fourth. The runner checks
the nine stage reports in Nomarch, three alert instances in Prometheus
and the same losses through Grafana's data source. For an automatic exit
after verification, run `make build` followed by
`python3 -B examples/monitoring/release_demo.py`.

## Check a preview after its pull request closes

[`make preview-cleanup`](../docs/preview-cleanup.md) compares six
GitHub Actions job outcomes with six saved Kubernetes responses.
The [read-only checker](../docs/preview-cleanup.md#check-saved-namespace-responses)
also works with Python alone. Neither command contacts a cluster.

## Check scheduled updates

Run `make bike-map` with stable Rust, Python 3.9+ and Make. The
[bike map](../docs/bike-map.md) replays four successful Kubernetes Jobs
on loopback. Only two of four planned times have fresh station data.
The [snapshot checker](bike-map/audit.py) works with Python alone.

```sh
python3 -B examples/bike-map/audit.py examples/bike-map/plan.json examples/bike-map/jobs.json
```

## Send release notes across three services

Run `make announcements` with stable Rust, Python 3.9+, Go 1.23+,
Node.js 20+ and Make. The [scheduler](announcements/run.py) hands the
same synthetic jobs to an [inbox worker](announcements/inbox.mjs) and
a [chat worker](announcements/chat.go). Find the missing workspace and
[compare three check-in policies](../docs/announcements.md) before
and after the repair. All posts stay in a temporary directory.

## Reproduce an incident and test the fix

To watch a client fall behind in your browser, run `make room-change`
from the repository root. The [conference schedule](../docs/incidents/room-change.md)
compares delivery with what two displays actually show. It uses stable
Rust, Go 1.23+, Python 3.9+ and Make.

To see the before and after without a build, save the
[offline guide](../docs/incidents/explore.html) and open it in a browser.
Each row includes the application evidence, the UUID and the service mask.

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

For a CI or platform team, try the [test matrix](../docs/incidents/ci-shards.md)
and [poster service](../docs/incidents/config-reload.md). The first runs
the Python tests in this checkout. The second probes three loopback
services with different configuration states.

```sh
python3 -B examples/use-cases/incidents.py ci-shards config-reload
python3 -B examples/use-cases/incidents.py ci-shards config-reload --fixed
```

For data and media workloads, compare an [hourly import](../docs/incidents/repeated-hour.md)
with a [podcast release](../docs/incidents/podcast-mix.md). The first
checks which rows survived the last write. The second generates and
decodes WAV files in memory without playing audio.

```sh
python3 -B examples/use-cases/incidents.py repeated-hour podcast-mix
python3 -B examples/use-cases/incidents.py repeated-hour podcast-mix --fixed
```

## Contents

| Directory or file | What it contains |
| --- | --- |
| [Duck race](duck-race) | Four-second configuration and a POSIX sender. |
| [Concert poll](encore) | Saved JSON Lines capture, two display times and a replay by tap UUID. |
| [Release notes](announcements) | Conditional delivery across Python, Node.js and Go. |
| [Search upgrade](search-upgrade) | Paired search probes, saved result comparisons and a CI check. |
| [Preview cleanup](preview-cleanup) | GitHub Actions job outcomes and a checker for saved namespace responses. |
| [Bike map](bike-map) | Scheduled updates, saved Kubernetes Jobs and HTTP freshness checks. |
| [Room change](room-change) | A browser schedule and two live conference displays. |
| [Application scenarios](use-cases) | SaaS signups and downloads, microservices, CI/CD, GitHub Actions, Kubernetes, backups, analytics and media. |
| [Monitoring](monitoring) | Grafana dashboard, Prometheus scrape configuration and alert tests, and a glibc comparison wrapper. |
| [config.json](config.json) | Two pipelines used with [Nomarch Bench](../bench/README.md). |

Both GitHub Actions templates are inactive. The [suite workflow](use-cases/github-actions.yml)
tracks [one run across Rust and Python](../docs/use-cases.md#github-checks).
The [matrix workflow](use-cases/github-shards.yml) tracks
[one UUID per planned job](../docs/incidents/ci-shards.md#try-the-optional-github-actions-workflow)
and checks the names of the successful tests.

The [rollout check](use-cases/k8s-rollout.sh) reads an existing
Deployment and probes an application URL when you explicitly run it.

## Check the examples

Run `make test` for the repository test suite. To check the Python
examples and monitoring files separately, run the following.

```sh
python3 -B -m unittest discover -s examples -p test_find.py
python3 -B -m unittest discover -s examples/use-cases
python3 -B -m unittest discover -s examples/room-change
python3 -B -m unittest discover -s examples/announcements
python3 -B -m unittest discover -s examples/bike-map
python3 -B -m unittest discover -s examples/monitoring
python3 -B -m unittest discover -s examples/search-upgrade
python3 -B -m unittest discover -s examples/preview-cleanup
python3 -B -m unittest discover -s examples/encore
actionlint examples/use-cases/github-actions.yml examples/use-cases/github-shards.yml
promtool check config examples/monitoring/prometheus.yml
promtool check rules examples/monitoring/alerts.yml
promtool test rules examples/monitoring/alerts.test.yml
```
