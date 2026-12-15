"""Replay a help desk's pending check-ins after a reporting worker restarts."""

import argparse
from collections import deque
from contextlib import closing
import http.client
import json
from pathlib import Path
import signal
import sqlite3
import tempfile
import time
from urllib.parse import urlsplit

from report import payload
from simulate import DEFAULT_BINARY, HERE, WINDOW, report_lines, running_server, terminate
from webhook import create_ticket, receive


PIPELINE = "webhook-delivery"
BATCH = 2


def initialize(db):
    # The insert and its pending check-in commit or roll back together.
    # Replaying a delivery that already has a ticket inserts neither row.
    db.executescript("""
        CREATE TABLE inbox (delivery TEXT PRIMARY KEY, attempt TEXT UNIQUE NOT NULL);
        CREATE TABLE tickets (id INTEGER PRIMARY KEY, attempt TEXT UNIQUE NOT NULL);
        CREATE TABLE outbox (
            service TEXT NOT NULL,
            attempt TEXT NOT NULL,
            PRIMARY KEY (service, attempt)
        );
        CREATE TRIGGER on_alert AFTER INSERT ON inbox BEGIN
            INSERT INTO outbox VALUES ('persisted', NEW.attempt);
        END;
        CREATE TRIGGER on_ticket AFTER INSERT ON tickets BEGIN
            INSERT INTO outbox VALUES ('effect-committed', NEW.attempt);
        END;
    """)


def pending(db, service):
    rows = db.execute(
        "SELECT attempt FROM outbox WHERE service = ? ORDER BY rowid LIMIT ?",
        (service, BATCH),
    )
    return [attempt for attempt, in rows]


def send(conn, service, attempts):
    """Return a delay only for a known, rejected batch on this local server."""
    if not attempts:
        raise ValueError("no pending check-ins")
    conn.request("POST", "/events", payload(PIPELINE, service, attempts),
                 {"Content-Type": "application/json"})
    response = conn.getresponse()
    body = response.read()
    if response.status == 200 and body == b"{}":
        return 0
    if (response.status == 503 and response.getheader("Retry-After") == "1"
            and json.loads(body) == {"error": "pipeline event limit reached"}):
        return 1
    raise RuntimeError(f"Unexpected check-in response, HTTP {response.status}")


def deliver(db, conn, service, retries=0):
    # This example has one sender. Never hold a write transaction over HTTP.
    attempts = pending(db, service)
    for retry in range(retries + 1):
        delay = send(conn, service, attempts)
        if not delay:
            with db:
                db.executemany("DELETE FROM outbox WHERE service = ? AND attempt = ?",
                               [(service, attempt) for attempt in attempts])
            return retry
        if retry == retries:
            break
        print(f"HTTP 503 · ID limit reached. Keeping {len(attempts)} rows for retry in {delay}s.")
        time.sleep(delay)
    raise RuntimeError("Retry budget exhausted. Check-ins remain pending.")


def publish(conn, queue, attempts):
    # Stand in for the broker. Only the two database writes use an outbox.
    queue.extend(attempts)
    if send(conn, "published", attempts):
        raise RuntimeError("Expected updates to fit for already admitted IDs")


def exercise(database, url):
    queue = deque()
    address = urlsplit(url).netloc

    with closing(sqlite3.connect(database)) as db, \
            closing(http.client.HTTPConnection(address, timeout=5)) as conn:
        initialize(db)
        first = [receive(db, name) for name in ("alert-a", "alert-b")]
        deliver(db, conn, "persisted")
        publish(conn, queue, first)
        while queue:
            create_ticket(db, queue.popleft())

        # Stop just after the HTTP acknowledgement, before the local DELETE.
        if send(conn, "effect-committed", pending(db, "effect-committed")):
            raise RuntimeError("Expected both tickets to complete")
        print("A and B · two tickets committed. Closing the sender before marking delivery.")

    with closing(sqlite3.connect(database)) as db, \
            closing(http.client.HTTPConnection(address, timeout=5)) as conn:
        if pending(db, "effect-committed") != first:
            raise RuntimeError("The pending rows did not survive the restart")
        deliver(db, conn, "effect-committed")
        print("A and B · resent the two original UUIDs in one POST.")

        # Completed IDs still occupy both slots. Only these new, previously
        # rejected IDs may wait for a fresh window in this example.
        second = [receive(db, name) for name in ("alert-c", "alert-d")]
        refused = deliver(db, conn, "persisted", retries=3)
        if not refused:
            raise RuntimeError("The first pair expired before we could demonstrate the ID limit")
        publish(conn, queue, second)
        create_ticket(db, queue.popleft())
        deliver(db, conn, "effect-committed")

        tickets = db.execute("SELECT attempt FROM tickets ORDER BY id").fetchall()
        if (tickets != [(attempt,) for attempt in first + second[:1]] or list(queue) != second[1:]
                or db.execute("SELECT count(*) FROM outbox").fetchone()[0]):
            raise RuntimeError("Expected three tickets, one queued alert and an empty outbox")
        print("C and D · both admitted. C has a ticket. D is still in the queue.")
        return first + second, refused


def verify(url, log, attempts, refused):
    expected = [f'event id {event} completed pipeline "{PIPELINE}" : {7:#034b}'
                for event in attempts[:3]]
    expected.append(f'event id {attempts[3]} did not complete pipeline "{PIPELINE}" : '
                    f'{3:#034b} missing ["effect-committed"]')
    actual = report_lines(log)
    if sorted(actual) != sorted(expected):
        raise RuntimeError(f"Expected {expected}\nReceived {actual}")

    with closing(http.client.HTTPConnection(urlsplit(url).netloc, timeout=5)) as conn:
        conn.request("GET", "/metrics")
        metrics = conn.getresponse().read().decode().splitlines()
    for suffix, count in {
        "events_added_total": 4, "events_updated_total": 9, "events_completed_total": 3,
        "events_expired_total": 4, "events_incomplete_total": 1, "events_suppressed_total": 0,
        "limit_rejected_total": refused, "tracked_events": 0, "batch_processing_seconds_count": 7,
    }.items():
        if f'nomarch_{suffix}{{pipeline="{PIPELINE}"}} {count}' not in metrics:
            raise RuntimeError(f"Expected {suffix} to be {count}")
    print(expected[-1])
    print("Verified 4 IDs, 9 updates, 3 tickets, 3 completions and 1 incomplete delivery.")


def run(binary, directory):
    config = json.loads((HERE / "config.json").read_text())
    pipeline = next(p for p in config["pipelines"] if p["name"] == PIPELINE)
    pipeline.update(max_seconds_to_reach_end=WINDOW, max_tracked_events=BATCH)
    config["pipelines"] = [pipeline]
    with running_server(binary, config, directory) as (_, url, log):
        attempts, refused = exercise(directory / "helpdesk.db", url)
        time.sleep(WINDOW + 1.5)
        verify(url, log, attempts, refused)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    binary = parser.parse_args().binary.resolve()
    if not binary.is_file():
        parser.error(f"missing {binary}, build ../nomarch with 'cargo build --release --locked' or pass --binary")
    try:
        with tempfile.TemporaryDirectory() as work:
            run(binary, Path(work))
    except KeyboardInterrupt:
        parser.exit(130, "Stopped the outbox example.\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
