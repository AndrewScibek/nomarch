"""Fill a rollout's tracking window and retry the next ID after expiry."""

import argparse
import http.client
import json
from pathlib import Path
import signal
import tempfile
import time
from urllib.parse import urlsplit
import uuid

from loopback import fetch
from report import admission_delay, report
from simulate import DEFAULT_BINARY, HERE, running_server, terminate


SIGNUP, CHECKS, ROLLOUT = "tenant-onboarding", "github-checks", "k8s-rollout"
SLOTS = 4


def configuration(monitor_seconds):
    config = json.loads((HERE / "config.json").read_text())
    pipelines = {p["name"]: p for p in config["pipelines"]}
    signup, checks, rollout = (pipelines[name] for name in (SIGNUP, CHECKS, ROLLOUT))
    signup.update(max_tracked_events=37, max_seconds_to_reach_end=max(90, monitor_seconds + 10),
                  log_metadata=False)
    checks.pop("max_tracked_events", None)
    checks.update(max_seconds_to_reach_end=max(300, monitor_seconds + 10), log_completions=False)
    rollout.update(max_tracked_events=SLOTS,
                   max_seconds_to_reach_end=max(75, monitor_seconds + 10) if monitor_seconds else 4)
    config["pipelines"] = [signup, checks, rollout]
    return config


def wait_for(port, targets, timeout=8):
    # Match only the simple, fixed names in this exercise. A real collector
    # should use a Prometheus parser for the full metric and label grammar.
    wanted = {f'nomarch_{name}{{pipeline="{pipe}"}} {value}'
              for pipe, values in targets.items() for name, value in values.items()}
    deadline = time.monotonic() + timeout
    while True:
        body = fetch(port, "/metrics")
        lines = set(body.decode().splitlines()) if body is not None else set()
        pending = wanted - lines
        if not pending:
            return lines
        if time.monotonic() > deadline:
            raise RuntimeError(f"Missing expected samples {sorted(pending)}")
        time.sleep(0.1)


def check_settings(lines, pipelines):
    confirmed = []
    for key, field, default in (
        ("tracking_limit_events", "max_tracked_events", 0),
        ("tracking_window_seconds", "max_seconds_to_reach_end", None),
        ("completion_logging_enabled", "log_completions", True),
        ("metadata_logging_enabled", "log_metadata", True),
    ):
        reported = {line for line in lines if line.startswith(f"nomarch_{key}{{")}
        if reported:
            expected = {f'nomarch_{key}{{pipeline="{p["name"]}"}} {int(p.get(field, default))}'
                        for p in pipelines}
            if reported != expected:
                raise RuntimeError(f"Unexpected settings for {key}")
            confirmed.append(field)
    return confirmed


def send_steps(url, pipeline, ids):
    for service in pipeline["services"]:
        report(url, pipeline["name"], service["name"], ids)


def fill(url, pipelines):
    origin = urlsplit(url)
    attempts = {p["name"]: [str(uuid.uuid4()) for _ in range(SLOTS)] for p in pipelines}
    for pipeline in pipelines:
        send_steps(url, pipeline, attempts[pipeline["name"]])

    # A retry for a known ID still fits at capacity.
    fifth = str(uuid.uuid4())
    conn = http.client.HTTPConnection(origin.hostname, origin.port, timeout=5)
    try:
        if admission_delay(conn, ROLLOUT, "applied", [fifth]) != 1:
            raise RuntimeError("The fifth rollout unexpectedly fit")
    finally:
        conn.close()
    report(url, ROLLOUT, "applied", attempts[ROLLOUT][:1])
    expected = {p["name"]: {"tracked_events": SLOTS, "events_completed_total": SLOTS,
                            "events_added_total": SLOTS, "limit_rejected_total": 0}
                for p in pipelines}
    expected[ROLLOUT].update(limit_rejected_total=1, events_updated_total=9)
    lines = wait_for(origin.port, expected)
    settings = check_settings(lines, pipelines)
    print("Reported settings", ", ".join(settings) or "unavailable on this server")
    print("Verified four completed IDs still occupy all four rollout slots. "
          "The fifth ID got HTTP 503 and a retry for a known ID got HTTP 200.", flush=True)
    return fifth


def run(binary, directory, monitor_seconds):
    config = configuration(monitor_seconds)
    pipelines = config["pipelines"]
    with running_server(binary, config, directory, 18081 if monitor_seconds else 0) as (_, url, _):
        fifth = fill(url, pipelines)
        if monitor_seconds:
            print(f"Open Pipeline snapshot in Grafana. Scrape {url}/metrics for the next {monitor_seconds}s.",
                  flush=True)
            time.sleep(monitor_seconds)
            return
        port = urlsplit(url).port
        wait_for(port, {ROLLOUT: {"events_expired_total": SLOTS, "tracked_events": 0}})
        rollout = next(p for p in pipelines if p["name"] == ROLLOUT)
        send_steps(url, rollout, [fifth])
        wait_for(port, {ROLLOUT: {"events_completed_total": 5, "tracked_events": 1,
                                  "events_added_total": 5, "events_updated_total": 11,
                                  "limit_rejected_total": 1, "events_incomplete_total": 0}})
        print("Verified the same fifth ID completed after the original four expired.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    parser.add_argument("--monitor-seconds", type=int, default=0,
                        help="hold the full window on port 18081 for Grafana instead of waiting for expiry")
    args = parser.parse_args()
    if args.monitor_seconds < 0:
        parser.error("--monitor-seconds must be nonnegative")
    binary = args.binary.resolve()
    if not binary.is_file():
        parser.error(f"missing {binary}, build the server at the repository root or pass --binary")
    try:
        with tempfile.TemporaryDirectory() as folder:
            run(binary, Path(folder), args.monitor_seconds)
    except KeyboardInterrupt:
        parser.exit(130, "Stopped the capacity example.\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
