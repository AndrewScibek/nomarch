"""Index two revisions of one product out of order. Run via simulate.py catalog-change."""

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import uuid

from report import report


@dataclass(frozen=True)
class Change:
    event: str
    sku: str
    revision: int
    title: str


def index_and_check(writer, reader, change):
    # A late delivery cannot replace a newer listing. Query through a
    # separate connection so the check sees only committed changes.
    with writer:
        writer.execute("""
            INSERT INTO listings VALUES (?, ?, ?)
            ON CONFLICT(sku) DO UPDATE SET revision=excluded.revision, title=excluded.title
            WHERE excluded.revision > listings.revision
        """, (change.sku, change.revision, change.title))
    visible = reader.execute(
        "SELECT revision, title FROM listings WHERE sku = ?", (change.sku,)
    ).fetchone()
    return visible == (change.revision, change.title)


def exercise_catalog(base_url):
    older = Change(str(uuid.uuid4()), "mug", 41, "Blue mug")
    newer = Change(str(uuid.uuid4()), "mug", 42, "Teal mug")
    events = [older.event, newer.event]
    # Both revisions reach the broker, cache worker and optional analytics.
    for service in ("published", "cache-invalidated", "analytics"):
        report(base_url, "catalog-change", service, events)

    with TemporaryDirectory() as work:
        path = Path(work) / "search.db"
        with closing(sqlite3.connect(path)) as writer, closing(sqlite3.connect(path)) as reader:
            writer.execute("CREATE TABLE listings (sku TEXT PRIMARY KEY, revision INTEGER, title TEXT)")
            # Version 42 arrives first. Then 41 arrives late, and 42 retries.
            for change in (newer, older, newer):
                if index_and_check(writer, reader, change):
                    report(base_url, "catalog-change", "search-visible", [change.event])
    return newer.event, older.event
