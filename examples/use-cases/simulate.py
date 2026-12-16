"""Run two attempts through each selected use case on a disposable loopback server."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time
import uuid

from report import report


HERE = Path(__file__).resolve().parent
DEFAULT_BINARY = HERE.parents[1] / "target/release/nomarch"
WINDOW = 2
SCRAPE_SECONDS = 15


def last_required(pipeline):
    return max(i for i, step in enumerate(pipeline["services"]) if step["required"])


def summary(pipeline):
    missing = pipeline["services"][last_required(pipeline)]["name"]
    return f"{pipeline['name']:<19} 1 complete, 1 missing {missing}"


def exercise(base_url, pipeline, *, labels=None):
    # A makes it through. B misses one required step, even if every optional
    # step succeeds. Repeating A at the last step keeps the totals identical.
    name = pipeline["name"]
    services = pipeline["services"]
    last = last_required(pipeline)
    if name == "tenant-onboarding":
        from tenant_onboarding import exercise_signup
        a, b = exercise_signup(base_url, labels)
    elif name == "saas-export":
        from saas_export import exercise_export
        a, b = exercise_export(base_url)
    elif name == "webhook-delivery":
        from webhook import exercise_webhook
        a, b = exercise_webhook(base_url, labels)
    elif name == "catalog-change":
        from catalog_change import exercise_catalog
        a, b = exercise_catalog(base_url)
    elif name == "release-candidate":
        from release_candidate import exercise_release
        a, b = exercise_release(base_url)
    elif name == "scheduled-backup":
        from scheduled_backup import exercise_backup
        a, b = exercise_backup(base_url)
    else:
        a, b = str(uuid.uuid4()), str(uuid.uuid4())
        for i, service in enumerate(services):
            if i != last:
                report(base_url, name, service["name"], [a, b])
        report(base_url, name, services[last]["name"], [a, a])
    mask = (1 << len(services)) - 1
    missing = services[last]["name"]
    return [
        f'event id {a} completed pipeline "{name}" : {mask:#034b}',
        f'event id {b} did not complete pipeline "{name}" : '
        f'{mask ^ (1 << last):#034b} missing ["{missing}"]',
    ]


def start_url(server, log):
    deadline = time.monotonic() + 10
    while server.poll() is None and time.monotonic() < deadline:
        match = re.search(r"listening on (127\.0\.0\.1:\d+)", log.read_text())
        if match:
            return "http://" + match[1]
        time.sleep(0.05)
    raise RuntimeError(f"Nomarch failed to start\n{log.read_text()}")


@contextmanager
def running_server(binary, config, directory, port=0):
    (directory / "config.json").write_text(json.dumps(config))
    log = directory / "nomarch.log"
    with log.open("wb") as output:
        server = subprocess.Popen(
            [str(binary)], cwd=directory, stdout=output, stderr=subprocess.STDOUT,
            env=dict(os.environ, NOMARCH_BIND=f"127.0.0.1:{port}"),
        )
        try:
            url = start_url(server, log)
            yield server, url, log
            if server.poll() is not None:
                raise RuntimeError(f"Nomarch stopped early\n{log.read_text()}")
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
                    raise


def report_lines(log):
    return re.findall(r"^.*? (event id .*)$", log.read_text(), re.MULTILINE)


def run(binary, config, directory, monitor_seconds, reports=False):
    # Keep the short smoke test on an OS-assigned port. The monitoring
    # example needs a stable scrape address and a window long enough to see.
    port = 18081 if monitor_seconds else 0
    window = SCRAPE_SECONDS if monitor_seconds else WINDOW
    for pipeline in config["pipelines"]:
        pipeline["max_seconds_to_reach_end"] = window
    with running_server(binary, config, directory, port) as (server, url, log):
        print(f"Waiting {window}s for startup suppression to end on {url}...", flush=True)
        time.sleep(window + 0.1)
        expected = []
        start = time.monotonic()
        if monitor_seconds:
            print(f"Generating check-ins for {monitor_seconds}s. Scrape {url}/metrics", flush=True)
        while True:
            if server.poll() is not None:
                raise RuntimeError("The example server stopped before the next round")
            for pipeline in config["pipelines"]:
                expected.extend(exercise(url, pipeline))
            remaining = start + monitor_seconds - time.monotonic()
            if remaining <= 0:
                break
            # Alternate busier and quieter periods on the chart.
            interval = 1 if int(time.monotonic() - start) % 60 < 30 else 3
            time.sleep(min(interval, remaining))
            if time.monotonic() >= start + monitor_seconds:
                break
        time.sleep(window + 1.5)  # Include the next one-second expiry tick.
        if monitor_seconds:
            print("Leaving the final counters visible for one more scrape...", flush=True)
            time.sleep(SCRAPE_SECONDS)
    actual = report_lines(log)
    if sorted(actual) != sorted(expected):
        raise RuntimeError(f"Expected {expected}\nReceived {actual}")
    if reports:
        for line in actual:
            print(line)
    elif not monitor_seconds:
        for pipeline in config["pipelines"]:
            print(summary(pipeline))
    print(f"Verified {len(actual)} reports.")


def main():
    config = json.loads((HERE / "config.json").read_text())
    names = [p["name"] for p in config["pipelines"]]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    parser.add_argument("--reports", action="store_true", help="Print the full reports with UUIDs and masks")
    parser.add_argument("--monitor-seconds", type=int, default=0, metavar="SECONDS",
                        help="Repeat on 127.0.0.1:18081 for the Prometheus example")
    parser.add_argument("pipelines", nargs="*", help="Default is all of " + ", ".join(names))
    args = parser.parse_args()
    if args.monitor_seconds < 0:
        parser.error("--monitor-seconds must be nonnegative")
    unknown = set(args.pipelines) - set(names)
    if unknown:
        parser.error("unknown pipeline(s) " + ", ".join(sorted(unknown)))
    if args.pipelines:
        config["pipelines"] = [p for p in config["pipelines"] if p["name"] in args.pipelines]
    binary = args.binary.resolve()
    if not binary.is_file():
        parser.error(f"missing {binary}, build the server at the repository root with 'cargo build --release --locked' or pass --binary")
    try:
        with tempfile.TemporaryDirectory() as work:
            run(binary, config, Path(work), args.monitor_seconds, args.reports)
    except KeyboardInterrupt:
        parser.exit(130, "Stopped the example.\n")


def terminate(signum, _frame):
    # A terminal or CI runner may signal only the Python process. Unwind
    # run() so it stops its own listener and removes the temporary files.
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
