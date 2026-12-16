# Which attempt shipped v42?

[All examples](../examples/README.md) · [Replay](../examples/use-cases/release_path.py) · [Grafana](grafana-demo.md)

Kubernetes says the Deployment is ready. Customers still see v41.
Use **one UUID per release attempt** to follow the same build from
GitHub Actions through packaging to the customer route.

## Try it locally

```sh
make release-demo
```

Open the printed URL. In **Loss reports**, select the `k8s-rollout` UUID
and choose **Look up this UUID**. Attempt 3 passed both earlier stages.
Its version check is missing. Paste attempt 4's UUID from the terminal
to see all three completions. Press Ctrl+C to stop.

![Four attempts to ship v42. Python fails first, a stylesheet is missing next, and a stale route stops the third attempt. Only the fourth succeeds.](diagrams/release-path.svg)

| Attempt | Missing check-in | Evidence |
| --- | --- | --- |
| 1 | `python-passed` | Rust passed. Python failed. |
| 2 | `smoke-passed` | The ZIP matched its checksum but lacked `site.css`. |
| 3 | `route-verified` | The Deployment was ready. The route returned v41. |
| 4 | None | The route returned v42. |

The replay downloads real ZIPs and checks a local HTTP route. It
simulates the test jobs, signing and Kubernetes status. It needs
[the local tools](../examples/README.md) and no cluster or GitHub account.

<details>
<summary>Run in a terminal with Rust and Python 3.9+</summary>

```sh
cargo build --release --locked
python3 -B examples/use-cases/release_path.py
```

Four attempts reach tests, three reach packaging and two reach rollout.
Nomarch verifies each stage separately. The script checks all nine reports.

</details>

## Carry the UUID through your tools

### github-checks

Use the [workflow template](../examples/use-cases/github-actions.yml).
It writes the UUID and attempt number to **Nomarch · github-checks** in
the run summary. Each suite reports after it passes. A partial rerun
skips reporting if it inherits an earlier attempt's ID. Rerun all jobs
to get a fresh UUID.

The template is inactive. Review it, set `NOMARCH_URL` to a trusted
endpoint the runners can reach and copy the file into `.github/workflows/`
to enable manual dispatch.

### release-candidate

Keep the UUID with the build digest. [Test the published ZIP](../examples/use-cases/release_candidate.py)
before reporting `smoke-passed`. A checksum can confirm that a broken
package arrived intact. Keep the deployment gate in CI.

### k8s-rollout

Pass the UUID as `EVENT_ID` to the [rollout probe](../examples/use-cases/k8s-rollout.sh).
Pin the revision and compare the route's response with a unique build ID.
A single probe confirms one response.

<details>
<summary>Probe an existing Deployment</summary>

Run after the deployment tool accepts the change. Replace the sample
values with your target and set `release_uuid` to the workflow UUID.
The script uses kubectl, curl, Python and a
POSIX shell. It reads the Deployment and contacts your version URL.

```sh
export NOMARCH_URL=http://127.0.0.1:8080
export KUBE_CONTEXT=staging NS=notes NAME=editor REVISION=42
export VERSION_URL=https://notes.example.invalid/version EXPECTED_BUILD=build-384
export EVENT_ID="$release_uuid"
examples/use-cases/k8s-rollout.sh
```

The [pinned rollout](https://kubernetes.io/docs/reference/kubectl/generated/kubectl_rollout/kubectl_rollout_status/)
must succeed. The probe expects HTTP 200 and the exact build ID with
an optional line ending. A monitoring error prints a warning.

</details>
