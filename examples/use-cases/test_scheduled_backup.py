from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

import scheduled_backup as backup


class ScheduledBackupTest(unittest.TestCase):
    def test_missing_corrupt_and_unrelated_archives_cannot_pass(self):
        with TemporaryDirectory() as work:
            directory = Path(work)
            database = directory / "notes.db"
            (directory / "note.txt").write_bytes(b"an attachment")
            self.assertFalse(backup.restore_verified(directory, "a"))
            self.assertFalse(database.exists())
            with closing(sqlite3.connect(database)) as archive:
                archive.execute("CREATE TABLE unrelated (id INTEGER)")
            self.assertFalse(backup.restore_verified(directory, "a"))
            database.write_bytes(b"corrupt archive")
            self.assertFalse(backup.restore_verified(directory, "a"))

    def test_restore_requires_the_right_revision_and_attachment(self):
        with TemporaryDirectory() as work:
            directory = Path(work) / "snapshot"
            self.assertFalse(backup.restore_verified(directory, "a"))
            backup.snapshot(directory, "a", include_attachment=True)
            self.assertTrue(backup.restore_verified(directory, "a"))
            self.assertFalse(backup.restore_verified(directory, "b"))
            (directory / "note.txt").write_bytes(b"different contents")
            self.assertFalse(backup.restore_verified(directory, "a"))
            (directory / "note.txt").unlink()
            with closing(sqlite3.connect(directory / "notes.db")) as archive:
                self.assertEqual(archive.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            self.assertFalse(backup.restore_verified(directory, "a"))

    def test_only_a_verified_restore_reports_success(self):
        url = "http://127.0.0.1:1"
        with patch.object(backup, "report") as report:
            first, second = backup.exercise_backup(url)
        self.assertNotEqual(first, second)
        self.assertEqual(report.call_args_list, [
            call(url, "scheduled-backup", service, [attempt])
            for service, attempt in [
                ("expected", first), ("job-complete", first),
                ("expected", second), ("job-complete", second),
                ("restore-verified", first), ("restore-verified", first),
            ]
        ])
