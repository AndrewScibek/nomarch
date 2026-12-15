# Nomarch examples

Runnable companions to the [Nomarch guides](https://github.com/AndrewScibek/nomarch/tree/master/docs).
This repository holds sample configurations, client code, integration
checks and monitoring templates. The tracker and its documentation live
in [AndrewScibek/nomarch](https://github.com/AndrewScibek/nomarch).

## Start here

Check out `nomarch` and `nomarch-examples` side by side. Run these commands
from `nomarch-examples` with a stable Rust toolchain and Python 3.9+ with
`sqlite3`.

```sh
cargo build --release --locked --manifest-path ../nomarch/Cargo.toml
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
for the [Grafana dashboard](examples/monitoring/nomarch.json).
Open **Pipeline snapshot** to compare the three pipelines. The columns
depend on the settings that the server exposes.

The [walkthroughs](https://github.com/AndrewScibek/nomarch/blob/master/docs/README.md)
start their commands from the sibling `nomarch` directory.

## Contents

| Directory or file | What it contains |
| --- | --- |
| [Duck race](examples/duck-race) | Four-second configuration and a POSIX sender. |
| [Application scenarios](examples/use-cases) | SaaS signups and downloads, microservices, CI/CD, GitHub Actions, Kubernetes and backup checks. |
| [Monitoring](examples/monitoring) | Grafana dashboard, Prometheus scrape configuration and alert tests, and a glibc comparison wrapper. |
| [config.json](config.json) | Two pipelines used with [Nomarch Bench](https://github.com/AndrewScibek/nomarch-bench). |

The [workflow](examples/use-cases/github-actions.yml) is an inactive
template. If installed in this repository, it runs tests from the server's
`master` branch alongside the examples on manual dispatch. Review the
checkout steps, replace the branch with a fixed revision for repeatable
runs, and set `NOMARCH_URL` to a trusted endpoint reachable by the runners.
For the [private server checkout](https://github.com/actions/checkout#checkout-multiple-repos-private),
set the `NOMARCH_READ_TOKEN` Actions secret to a credential with read
access to the server repository's contents. The workflow's default
token only covers the current repository.
The [rollout check](examples/use-cases/k8s-rollout.sh) reads an existing
Deployment and probes an application URL when you explicitly run it.

## Check the examples

```sh
python3 -B -m unittest discover -s examples/use-cases
actionlint examples/use-cases/github-actions.yml
promtool check config examples/monitoring/prometheus.yml
promtool check rules examples/monitoring/alerts.yml
promtool test rules examples/monitoring/alerts.test.yml
```
