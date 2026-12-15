"""Back up a notes app and verify an actual restore. Run via simulate.py scheduled-backup."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import uuid

from report import report


def snapshot(directory, attempt, include_attachment):
    # The app stores a note in SQLite and its attachment on another volume.
    attachment = b"Remember to water the basil.\n"
    directory.mkdir()
    with closing(sqlite3.connect(":memory:")) as source:
        with source:
            source.execute("CREATE TABLE notes (revision TEXT, attachment_sha256 TEXT)")
            source.execute("INSERT INTO notes VALUES (?, ?)", (attempt, sha256(attachment).hexdigest()))
        with closing(sqlite3.connect(directory / "notes.db")) as archive:
            source.backup(archive)
    if include_attachment:
        (directory / "note.txt").write_bytes(attachment)


def restore_verified(directory, attempt):
    database, attachment = directory / "notes.db", directory / "note.txt"
    # Restore into a new database. A valid SQLite file alone cannot tell
    # us whether the app can load the attachment belonging to this revision.
    try:
        with closing(sqlite3.connect(":memory:")) as restored:
            uri = database.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as archive:
                archive.backup(restored)
            if restored.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                return False
            rows = restored.execute("SELECT revision, attachment_sha256 FROM notes").fetchall()
            return rows == [(attempt, sha256(attachment.read_bytes()).hexdigest())]
    except (OSError, sqlite3.DatabaseError):
        # A missing file, corrupt archive or wrong schema cannot earn a
        # check-in. A real verification Job should also log the error.
        return False


def exercise_backup(base_url):
    def check_in(service, attempt):
        report(base_url, "scheduled-backup", service, [attempt])

    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    with TemporaryDirectory() as work:
        for attempt in (first, second):
            # The scheduler records the expectation before the Job starts.
            check_in("expected", attempt)
            snapshot(Path(work) / attempt, attempt, include_attachment=attempt == first)
            check_in("job-complete", attempt)

        # Retry the first verification. The second Job also finished, but
        # it copied only the database and left the attachment behind.
        for attempt in (first, first, second):
            if restore_verified(Path(work) / attempt, attempt):
                check_in("restore-verified", attempt)
    return first, second
