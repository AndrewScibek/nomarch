"""A help desk turns provider alerts into tickets. Run via simulate.py webhook-delivery."""

from collections import deque
from contextlib import closing
import sqlite3
import uuid

from report import report


def receive(db, delivery):
    # The provider key identifies a delivery. A provider retry must reuse
    # the original attempt UUID even if our HTTP response was lost.
    with db:
        db.execute(
            "INSERT INTO inbox VALUES (?, ?) ON CONFLICT(delivery) DO NOTHING",
            (delivery, str(uuid.uuid4())),
        )
        return db.execute("SELECT attempt FROM inbox WHERE delivery = ?", (delivery,)).fetchone()[0]


def create_ticket(db, attempt):
    # An acknowledgement can be lost after commit. A redelivery should
    # confirm the existing ticket without opening another one.
    with db:
        db.execute(
            "INSERT INTO tickets(attempt) VALUES (?) ON CONFLICT(attempt) DO NOTHING",
            (attempt,),
        )


def exercise_webhook(base_url, labels=None):
    queue = deque()

    def check_in(service, attempt):
        report(base_url, "webhook-delivery", service, [attempt])

    # Isolate each run. Real workers would use a shared database and broker.
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE inbox (delivery TEXT PRIMARY KEY, attempt TEXT UNIQUE NOT NULL);
            CREATE TABLE tickets (id INTEGER PRIMARY KEY, attempt TEXT UNIQUE NOT NULL);
        """)
        for delivery in ("alert-41", "alert-42"):
            attempt = receive(db, delivery)
            check_in("persisted", attempt)
            queue.append(attempt)
            check_in("published", attempt)

        first = queue.popleft()
        if receive(db, "alert-41") != first:
            raise RuntimeError("provider retry changed the attempt UUID")

        # Lose the first acknowledgement and redeliver the same message.
        # The consumer then stalls with the second alert still in the queue.
        for _ in range(2):
            create_ticket(db, first)
            check_in("effect-committed", first)

        tickets = db.execute("SELECT attempt FROM tickets").fetchall()
        if tickets != [(first,)] or len(queue) != 1 or queue[0] == first:
            raise RuntimeError("expected one ticket and one unprocessed alert")
        if labels is not None:
            for delivery, event in db.execute("SELECT delivery, attempt FROM inbox"):
                state = "still queued" if event in queue else "one ticket after retry"
                labels[event] = f"{delivery} · {state}"
        return first, queue[0]
