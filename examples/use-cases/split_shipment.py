"""One order ships in two boxes. A timestamp-only cursor skips a scan."""

from contextlib import closing
import sqlite3
import uuid

from report import report


def pages(db, fixed):
    # The carrier supplies a stable sequence number to break ties within a second.
    second, sequence = -1, -1
    while True:
        if fixed:
            rows = db.execute("""
                SELECT second, sequence, box FROM scans
                WHERE (second, sequence) > (?, ?)
                ORDER BY second, sequence LIMIT 2
            """, (second, sequence)).fetchall()
        else:
            rows = db.execute("""
                SELECT second, sequence, box FROM scans
                WHERE second > ?
                ORDER BY second, sequence LIMIT 2
            """, (second,)).fetchall()
        if not rows:
            return
        yield rows
        second, sequence, _ = rows[-1]


def exercise(origin, fixed):
    """The carrier scanned both boxes. The importer missed the second one."""
    # One order number would let the first box finish the entire shipment.
    manifest = {box: str(uuid.uuid4()) for box in ("Turntable", "Speakers")}
    report(origin, "split-shipment", "expected", list(manifest.values()))
    for box in manifest:
        report(origin, "split-shipment", "packed", [manifest[box]])

    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE scans (second INTEGER, sequence INTEGER PRIMARY KEY, box TEXT);
            INSERT INTO scans VALUES (42, 101, 'Turntable'), (42, 102, 'Turntable'),
                                     (42, 103, 'Speakers');
        """)
        imported = {box: [] for box in manifest}
        for page in pages(db, fixed):
            for _, sequence, box in page:
                imported[box].append(str(sequence))
            report(origin, "split-shipment", "carrier-scan", [manifest[box] for _, _, box in page])
        evidence = {}
        for box, event in manifest.items():
            count, = db.execute("SELECT COUNT(*) FROM scans WHERE box = ?", (box,)).fetchone()
            scans = ", ".join(imported[box]) or "none"
            evidence[box] = (event, f"carrier rows {count} · imported {scans}")
        return evidence
