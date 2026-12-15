# Which attempt actually shipped v42?

[Docs](README.md) · [Run the example](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/use-cases/release_path.py) · [Check the configuration](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/use-cases/config.json)

The runnable files are in the [private examples checkout](README.md#run-the-examples).
Start the commands below in the `nomarch` directory.

A team tries to ship v42 four times. The tests eventually pass, the build
is published and Kubernetes says the Deployment is ready. A customer
still sees v41. Which attempt reached the customer-facing route?

Give each **full release attempt** a UUID. Pass it from GitHub Actions to
the package job and the deploy tool. Now you can look up one attempt
across all three stages, even when the version string stays the same.

![Attempt one stops at the Python suite, two at a missing stylesheet and three at a stale route. Attempt four serves v42.](diagrams/release-path.svg)

## Try it locally

From the repository root, use a stable Rust toolchain and Python 3.9+
with the standard library.

```sh
cargo build --release --locked
python3 -B ../nomarch-examples/examples/use-cases/release_path.py
```

The script runs Nomarch on a temporary loopback port, waits out startup
suppression and sends 27 check-ins. It builds ZIP files, downloads them
over HTTP, checks their contents and probes a local `/version` route.
It models the test results, signing, deployment and readiness signals.
It needs no GitHub credentials, signing keys or cluster access.

Look at the third UUID in the output. Two stages completed. The rollout
has both `applied` and `rollout-ready`, but its last check-in is missing.

```text
did not complete pipeline "k8s-rollout" : 0b00000000000000000000000000000011 missing ["route-verified"]
```

The script checks all nine reports, including the exact UUIDs and masks,
before printing them by attempt. You should see this final line.

```text
Verified 4 attempts, 6 completed stages and 3 incomplete stages.
```

## Find the first missing check-in

| Attempt | Missing check-in | What happened here | Where to look in your release |
| --- | --- | --- | --- |
| 1 | `python-passed` | Rust passed. Python failed. Packaging never started. | Open the [matrix job and its reporting step](use-cases.md#github-checks). A cancellation or a failed POST can leave the same gap. |
| 2 | `smoke-passed` | The downloaded ZIP matched the build digest but lacked `site.css`. | [Inspect the published bytes](use-cases.md#release-candidate) and the files selected by the build. |
| 3 | `route-verified` | The Deployment was ready. The HTTP probe read `v41`. | [Check the pinned revision](use-cases.md#k8s-rollout), then probe through the same hostname and path as a customer. |
| 4 | None | Both suites passed, the ZIP included the stylesheet and the probe read `v42`. | Keep this UUID with the release record. It leaves the other three attempts intact. |

Nomarch tells you which check-ins it saw. The job logs, downloaded file
and HTTP response explain why a check-in was missing. Keep the decision
to continue or stop in your CI/CD system.

## Why are there nine reports for four attempts?

Nomarch tracks each UUID separately **within each pipeline**. Attempt 4
has one UUID and three independent completions. Every stage gets its
own clock, starting when its first check-in reaches the processor.

| Pipeline | Attempts seen | Check-ins | Completed | Incomplete | Example deadline |
| --- | ---: | ---: | ---: | ---: | ---: |
| `github-checks` | 4 | 11 | 3 | 1 | 20 min |
| `release-candidate` | 3 | 11 | 2 | 1 | 30 min |
| `k8s-rollout` | 2 | 5 | 1 | 1 | 10 min |

The local script shortens all three deadlines to two seconds. Choose
your own [deadlines](operations.md#deadlines-and-retries) to include the
time each stage spends waiting for workers and retries. Summing the
completion counters here would count six stages. Only one full attempt
reached the expected route.

**What if packaging never starts?** For attempt 1 that was deliberate.
A broken trigger after a passing test could also leave no build record.
If every passing run should start a build, add a handoff check. Have
the upstream job report `build-requested` when it queues work and the
builder report `build-started` when it picks up the same UUID. Then an
unclaimed request can expire with `build-started` missing.

## Carry the UUID through your tools

1. Record the [GitHub run ID, attempt and generated UUID](use-cases.md#match-the-uuid-to-a-workflow-attempt)
   together. A full rerun gets a fresh UUID even for the same commit.
2. Pass the UUID as a job output alongside the digest of the bytes to deploy.
   Keep the digest, version and revision in your release records. A version
   label alone cannot distinguish two builds of v42.
3. Send that UUID as `EVENT_ID` to the [rollout probe](https://github.com/AndrewScibek/nomarch-examples/blob/master/examples/use-cases/k8s-rollout.sh).
   If several builds can share a version string, serve and check a unique
   build identifier. One successful request only proves what that request saw.
4. For a retry of a check-in, keep the same UUID and
   [route it to the same instance](routing.md) within that stage's window.
   For a separate deployment of the same artifact, use a new deployment UUID
   and keep its link to the build in your deployment tool.
