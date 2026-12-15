# Alert on missed steps and rejected batches

[Docs](README.md) · [Grafana](grafana.md) · [Rules](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/monitoring/alerts.yml) · [Rule tests](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/monitoring/alerts.test.yml)

The runnable files are in the [private examples checkout](README.md#run-the-examples).
Start the commands below in the `nomarch` directory.

A release can be worth investigating after **one** missed smoke test.
For a busy signup service, you might want to act on a sustained rise
in incomplete signups. These examples give each a different trigger
and keep admission failures separate from missing check-ins.

## Pick a trigger

| Alert | Example condition | First place to look |
| --- | --- | --- |
| `NomarchScrapeFailed` | A configured target fails scrapes for 2 minutes | Prometheus target status, listener and network path |
| `NomarchQueueFull` | The queue rejected a batch in the last 5 minutes | Queue depth, stdout speed and a spike in expiries |
| `NomarchIDLimitReached` | A batch exceeded an ID cap in the last 5 minutes | [Free slots and batch size](capacity.md#start-with-the-busiest-window) |
| `NomarchAdmissionUnavailable` | A processor or its reply was unavailable in the last 5 minutes | HTTP responses and processor health. Admission may be uncertain. |
| `NomarchCheckInMissing` | A CI run, rollout or backup expired incomplete in the last 5 minutes | The UUID and named worker in the loss report |
| `NomarchHighIncompleteRate` | The 5-minute average exceeds 0.1 incomplete IDs/s for 5 continuous minutes | The busiest missing service and its queue delays |

The first four rules cover the whole `nomarch` scrape job. The fifth
selects `github-checks`, `release-candidate`, `k8s-rollout` and
`scheduled-backup`. The sixth selects `tenant-onboarding`, `saas-export`,
`webhook-delivery` and `catalog-change`. Edit the job and pipeline
selectors to match your configuration. Choose an acceptable rate and
duration for each application. A threshold of 0.1/s equals six per minute.

Nomarch can report a missing step only if **some** service reported
that UUID and the window expired. If a workflow never starts, use an
[independent observer](use-cases.md#scheduled-backup) for the expected
dispatch. Startup-suppressed losses have a separate counter. A target
removed from discovery can also disappear from `up`. Check expected
target inventory separately.

## Test without a running server

From the repository root, use `promtool` from the Prometheus distribution.

```sh
promtool check rules ../nomarch-examples/examples/monitoring/alerts.yml
promtool test rules ../nomarch-examples/examples/monitoring/alerts.test.yml
```

The [rule tests](https://prometheus.io/docs/prometheus/latest/configuration/unit_testing_rules/)
supply synthetic time series, including counter resets, a brief scrape
failure, another job with the same pipeline names and a sustained loss.
The checks cover alert labels, annotations, firing and recovery.

## Watch the example in Prometheus

The [dashboard](grafana.md) works without these rules. To try them,
use a fresh Prometheus process with the sample scrape job. The following
commands use a temporary config and time series database. There is no
notification destination.

In one terminal at the repository root, use free loopback ports 9090
and 18081. Leave Prometheus running while you start the simulator.

```sh
run=$(mktemp -d)
cp ../nomarch-examples/examples/monitoring/alerts.yml ../nomarch-examples/examples/monitoring/prometheus.yml "$run/"
printf '\nrule_files:\n  - alerts.yml\n' >> "$run/prometheus.yml"
promtool check config "$run/prometheus.yml"
prometheus --config.file="$run/prometheus.yml" \
  --storage.tsdb.path="$run/data" --web.listen-address=127.0.0.1:9090
```

In a second terminal at the repository root, use Python 3.9+ and a
stable Rust toolchain. The simulator uses a 15-second tracking window.
It sends traffic for seven minutes to give the sustained alert time
to fire. Allow about eight minutes for the entire run.

```sh
cargo build --release --locked
python3 -B ../nomarch-examples/examples/use-cases/simulate.py --monitor-seconds 420 \
  tenant-onboarding github-checks k8s-rollout
```

Open [Prometheus Alerts](http://127.0.0.1:9090/alerts) and compare with
the same time range in [Grafana](grafana.md#import-the-dashboard).

1. The first incomplete expiries should trigger `NomarchCheckInMissing`
   for GitHub Actions and Kubernetes after Prometheus observes an increase.
2. The onboarding alert starts in **Pending** once its rate exceeds the
   threshold. It reaches **Firing** after five continuous minutes above it.
3. When the simulator finishes it closes its listener. If you leave
   Prometheus running, expect `NomarchScrapeFailed` after two minutes of
   failed scrapes. Stop Prometheus with Ctrl+C to end the example.

Query the active alerts in Prometheus or use the Prometheus data source
in Grafana. Once all three conditions fire, expect one series each for
`github-checks`, `k8s-rollout` and `tenant-onboarding`. Change the state
to `pending` to catch the onboarding alert during its five-minute wait.

```promql
ALERTS{job="nomarch",alertstate="firing"}
```

## Investigate an alert

Select the same job, instance and pipeline in Grafana. Check rejection
counters first. A dropped or unconfirmed check-in can make a successful
worker appear to be missing. Use the [response guide](operations.md#responses)
when retrying. Match the UUID from stdout to one application attempt.
The rules use job, instance and pipeline names. Keep those labels
free of UUIDs and customer details.

Prometheus [counter functions](https://prometheus.io/docs/prometheus/latest/querying/functions/#increase)
adjust for resets and extrapolate between scrapes. The values are estimates.
The rules for single incidents use a positive increase so a quiet workflow
doesn't need a second failure. An alert can clear when the increase ages
out of the five-minute range. Confirm recovery with the next expected
successful attempt.

[Prometheus alerting rules](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)
evaluate alert state. Sending notifications requires a separately
configured receiver. Review the [rule loading configuration](https://prometheus.io/docs/prometheus/latest/configuration/configuration/)
and adapt the examples before using them with a shared server.
