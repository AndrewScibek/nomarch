# Pick an example

Run one command from the repository root. Each starts a temporary local
server and dashboard, checks the results and prints a URL. Open it,
inspect **Loss reports**, then press Ctrl+C in the terminal to stop.

| Command | What to look for |
| --- | --- |
| `make signup` | [SaaS signup](../docs/use-cases.md#tenant-onboarding) — Alex is an owner in Studio but a viewer in Garden. |
| `make webhook` | [Microservices](../docs/use-cases.md#webhook-delivery) — Two deliveries of one alert create one ticket. A second alert stays queued. |
| `make release-demo` | [CI/CD](../docs/release-path.md) — Follow v42 from GitHub Actions to Kubernetes. Only the fourth attempt serves the right build. |
| `make encore` | [Concert poll](../docs/encore/README.md) — Wait 251 ms to display the vote and a different song leads. |

You need stable Rust, Go 1.23+, Python 3.9+ with SQLite and Make.
The examples use synthetic data and run without a cluster or GitHub runner.

**Browser only?** Download the [poll](../docs/encore/index.html) with
**Download raw file** and open it locally. **Terminal only?** Use the
[Python commands](../docs/use-cases.md#run-the-examples) after building the server.

`make examples` prints this list. `make smoke` verifies all eight
[server configurations](use-cases/config.json) and exits.
