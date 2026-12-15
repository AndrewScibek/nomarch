"""A radio station publishes play counts for two different hours named 01:00."""

from contextlib import closing
from datetime import datetime, timezone
import sqlite3
import uuid

from report import report


# These offsets come from the station feed. No local timezone database is needed.
HOURS = [
    ("2025-11-02T01:00:00-04:00", 14),
    ("2025-11-02T01:00:00-05:00", 21),
    ("2025-11-02T02:00:00-05:00", 7),
]


def hour_key(timestamp, fixed):
    at = datetime.fromisoformat(timestamp)
    if at.utcoffset() is None:
        raise ValueError("The station must supply a UTC offset")
    if fixed:
        return at.astimezone(timezone.utc).isoformat()
    return at.replace(tzinfo=None).isoformat()  # The original importer drops the offset.


def exercise(origin, fixed):
    """Every hourly write committed. Why did 14 plays disappear from the report?"""
    manifest = {stamp: str(uuid.uuid4()) for stamp, _ in HOURS}
    report(origin, "repeated-hour", "expected", list(manifest.values()))
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE plays (bucket TEXT PRIMARY KEY, event TEXT, count INTEGER)")
        for stamp, count in HOURS:
            event = manifest[stamp]
            with db:
                db.execute("""
                    INSERT INTO plays VALUES (?, ?, ?)
                    ON CONFLICT(bucket) DO UPDATE SET event = excluded.event, count = excluded.count
                """, (hour_key(stamp, fixed), event, count))
            report(origin, "repeated-hour", "written", [event])

        # Check only after the whole import. The next write can replace a row.
        total, = db.execute("SELECT SUM(count) FROM plays").fetchone()
        evidence = {}
        for stamp, count in HOURS:
            event = manifest[stamp]
            row = db.execute("SELECT event, count FROM plays WHERE bucket = ?",
                             (hour_key(stamp, fixed),)).fetchone()
            if row == (event, count):
                report(origin, "repeated-hour", "visible", [event])
            label = stamp[11:16] + " " + stamp[-6:]
            value = f"{row[1]} in bucket" if row else "no row"
            evidence[label] = (event, f"wrote {count} · {value} · report total {total}")
    return evidence
