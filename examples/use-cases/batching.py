"""Batch webhook check-ins by service. Flush when a batch fills or a timer fires."""

import argparse
from contextlib import closing
from dataclasses import dataclass
import http.client
import json
from pathlib import Path
import signal
import tempfile
import time
from urllib.parse import urlsplit
import uuid

from report import payload
from simulate import DEFAULT_BINARY, HERE, WINDOW, report_lines, running_server, terminate


PIPELINE = "webhook-delivery"
STEPS = ("persisted", "published", "effect-committed")


@dataclass(frozen=True)
class Batch:
    due_ms: int
    service: str
    rows: tuple  # (ready_ms, UUID) pairs for this service
    reason: str

    def body(self):
        return payload(PIPELINE, self.service, [event for _, event in self.rows]).encode()


def schedule(observations, limit, wait_ms):
    """Plan one pipeline and destination on a logical clock, in arrival order."""
    if limit < 1 or wait_ms < 0:
        raise ValueError("The batch size must be positive and the wait nonnegative")
    pending = {}
    previous = 0

    def due(now):
        # The oldest outstanding row sets the deadline. The three service
        # queues are in insertion order, so timers expire in that order.
        while pending:
            service = next(iter(pending))
            deadline = pending[service][0][0] + wait_ms
            if deadline > now:
                break
            yield Batch(deadline, service, tuple(pending.pop(service)), "timer")

    for at, service, event in observations:
        if at < previous or service not in STEPS:
            raise ValueError("Expected ordered webhook observations")
        previous = at
        yield from due(at)
        rows = pending.setdefault(service, [])
        rows.append((at, event))
        if len(rows) == limit:
            yield Batch(at, service, tuple(pending.pop(service)), "size")
    yield from due(previous + wait_ms)


def configuration(window):
    config = json.loads((HERE / "config.json").read_text())
    pipeline = next(p for p in config["pipelines"] if p["name"] == PIPELINE)
    pipeline["max_seconds_to_reach_end"] = window
    config["pipelines"] = [pipeline]
    return config


def post(conn, body):
    conn.request("POST", "/events", body, {"Content-Type": "application/json"})
    response = conn.getresponse()
    if response.status != 200 or response.read() != b"{}":
        raise RuntimeError(f"Check-in failed, HTTP {response.status}")


def verify(conn, log, attempts, requests, incomplete):
    completed = len(attempts) - int(incomplete)
    expected = [f'event id {event} completed pipeline "{PIPELINE}" : {7:#034b}'
                for event in attempts[:completed]]
    if incomplete:
        expected.append(f'event id {attempts[-1]} did not complete pipeline "{PIPELINE}" : '
                        f'{3:#034b} missing ["effect-committed"]')
    if sorted(report_lines(log)) != sorted(expected):
        raise RuntimeError("Unexpected event IDs, service masks or missing steps")
    counters = {
        "batch_processing_seconds_count": requests, "events_added_total": len(attempts),
        "events_updated_total": 2 * len(attempts), "events_completed_total": completed,
        "events_incomplete_total": int(incomplete), "events_suppressed_total": 0,
        "limit_rejected_total": 0, "queue_full_total": 0,
    }
    # Per-pipeline counters and processing times publish on a one-second
    # tick. Wait for a consistent sample outside the timed section.
    required = {f'nomarch_{suffix}{{pipeline="{PIPELINE}"}} {count}' for suffix, count in counters.items()}
    deadline = time.monotonic() + 3
    while True:
        conn.request("GET", "/metrics")
        response = conn.getresponse()
        lines = set(response.read().decode().splitlines())
        missing = required - lines
        if response.status == 200 and not missing:
            return
        if response.status != 200 or time.monotonic() >= deadline:
            raise RuntimeError(f"HTTP {response.status}, missing metrics {missing}")
        time.sleep(0.1)


def example(attempts):
    # A retry repeats the first committed effect. The last alert is still queued.
    for i, at in enumerate((0, 1, 2, 3, 4, 5, 6, 7, 40, 60, 62, 64)):
        for service in STEPS:
            event = attempts[0] if service == "effect-committed" and i == 11 else attempts[i]
            yield at, service, event


def send_example(conn, attempts, *, verbose=False):
    """Send the scheduled webhook check-ins to an already warmed-up server."""
    batches = list(schedule(example(attempts), limit=4, wait_ms=10))
    start = time.monotonic()
    for batch in batches:
        remaining = start + batch.due_ms / 1000 - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        post(conn, batch.body())
        if verbose and batch.service == "effect-committed":
            label = "check-in" if len(batch.rows) == 1 else "check-ins"
            print(f"{batch.due_ms:2} ms · {batch.reason:5} · {len(batch.rows)} {label}")
    return len(batches)


def run(binary, directory):
    attempts = [str(uuid.uuid4()) for _ in range(12)]
    with running_server(binary, configuration(WINDOW), directory) as (_, origin, log):
        time.sleep(WINDOW + 0.1)  # Let startup suppression finish.
        with closing(http.client.HTTPConnection(urlsplit(origin).netloc, timeout=5)) as conn:
            count = send_example(conn, attempts, verbose=True)
            time.sleep(WINDOW + 1.5)
            verify(conn, log, attempts, count, incomplete=True)
    print(f"Verified 36 check-ins in {count} requests, 11 completions and 1 loss.")
    print(f"Retried {attempts[0]}. Missing effect-committed for {attempts[-1]}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    binary = parser.parse_args().binary.resolve()
    if not binary.is_file():
        parser.error(f"missing {binary}, build the server at the repository root with 'cargo build --release --locked' or pass --binary")
    try:
        with tempfile.TemporaryDirectory() as work:
            run(binary, Path(work))
    except KeyboardInterrupt:
        parser.exit(130, "Stopped the batching example.\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
