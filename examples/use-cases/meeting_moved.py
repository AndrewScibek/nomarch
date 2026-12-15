"""A calendar edit must remove the old reminder and schedule the new one."""

from contextlib import closing
import sqlite3
import uuid

from report import report


def reschedule(db, meeting, event, fixed):
    # Each meeting moves from 09:00 to 10:00. Its reminder is due 15 minutes earlier.
    with db:
        db.execute("UPDATE meetings SET starts = '10:00', revision = ? WHERE name = ?",
                   (event, meeting))
        if fixed:
            # Here both tables live in the same database. Commit all three writes together.
            db.execute("DELETE FROM reminders WHERE meeting = ? AND revision = 'old'", (meeting,))
            db.execute("INSERT INTO reminders VALUES (?, ?, '09:45')", (meeting, event))
    if not fixed:
        # Two separate jobs can stall independently after the calendar edit commits.
        if meeting != "Design":
            with db:
                db.execute("DELETE FROM reminders WHERE meeting = ? AND revision = 'old'", (meeting,))
        if meeting != "Launch":
            with db:
                db.execute("INSERT INTO reminders VALUES (?, ?, '09:45')", (meeting, event))


def exercise(origin, fixed):
    """Three meetings, three reminders. One meeting has both times and another has none."""
    events = {name: str(uuid.uuid4()) for name in ("Design", "Launch", "Rehearsal")}
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE meetings (name TEXT PRIMARY KEY, starts TEXT, revision TEXT);
            CREATE TABLE reminders (meeting TEXT, revision TEXT, due TEXT,
                                    PRIMARY KEY (meeting, revision));
        """)
        with db:
            for name in events:
                db.execute("INSERT INTO meetings VALUES (?, '09:00', 'old')", (name,))
                db.execute("INSERT INTO reminders VALUES (?, 'old', '08:45')", (name,))

        evidence = {}
        for name, event in events.items():
            reschedule(db, name, event, fixed)
            row = db.execute("SELECT starts, revision FROM meetings WHERE name = ?", (name,)).fetchone()
            if row == ("10:00", event):
                report(origin, "meeting-moved", "time-saved", [event])
            pending = db.execute(
                "SELECT revision, due FROM reminders WHERE meeting = ? ORDER BY due", (name,)
            ).fetchall()
            if all(revision != "old" for revision, _ in pending):
                report(origin, "meeting-moved", "old-cancelled", [event])
            if (event, "09:45") in pending:
                report(origin, "meeting-moved", "new-scheduled", [event])
            times = ", ".join(due for _, due in pending) or "none"
            evidence[name] = (event, f"meeting at {row[0]} · pending reminders {times}")
        return evidence
