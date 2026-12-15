"""Check the worker evidence independently of the server log."""

from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid

import incidents
import meeting_moved
import split_shipment


class MeetingTests(unittest.TestCase):
    def test_the_total_stays_at_three_when_two_meetings_are_wrong(self):
        for fixed in (False, True):
            with self.subTest(fixed=fixed), patch.object(meeting_moved, "report") as send:
                items = meeting_moved.exercise("local", fixed)
                self.assertEqual(len({uuid.UUID(event) for event, _ in items.values()}), 3)
                times = {name: detail.split("pending reminders ")[1] for name, (_, detail) in items.items()}
                self.assertEqual(times, {
                    "Design": "09:45" if fixed else "08:45, 09:45",
                    "Launch": "09:45" if fixed else "none",
                    "Rehearsal": "09:45",
                })
                for name, (event, _) in items.items():
                    observed = [args[2] for args, _ in send.call_args_list if args[3] == [event]]
                    wanted = ["time-saved"]
                    if fixed or name != "Design":
                        wanted.append("old-cancelled")
                    if fixed or name != "Launch":
                        wanted.append("new-scheduled")
                    self.assertEqual(observed, wanted)

    def test_new_job_failure_rolls_the_entire_repaired_edit_back(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
                CREATE TABLE meetings(name TEXT, starts TEXT, revision TEXT);
                INSERT INTO meetings VALUES ('Design', '09:00', 'old');
                CREATE TABLE reminders(meeting TEXT, revision TEXT, due TEXT CHECK (due != '09:45'));
                INSERT INTO reminders VALUES ('Design', 'old', '08:45');
            """)
            with self.assertRaises(sqlite3.IntegrityError):
                meeting_moved.reschedule(db, "Design", "next", fixed=True)
            self.assertEqual(db.execute("SELECT * FROM meetings").fetchall(), [("Design", "09:00", "old")])
            self.assertEqual(db.execute("SELECT * FROM reminders").fetchall(), [("Design", "old", "08:45")])


class ShipmentTests(unittest.TestCase):
    def test_time_and_sequence_cover_page_boundaries(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE scans(second INTEGER, sequence INTEGER PRIMARY KEY, box TEXT)")
            rows = [(0, 50, "A"), (42, 1, "B"), (42, 2, "C"), (42, 3, "D"), (42, 4, "E"), (43, 5, "F")]
            db.executemany("INSERT INTO scans VALUES (?, ?, ?)", reversed(rows))
            self.assertEqual(list(split_shipment.pages(db, fixed=False)), [rows[:2], rows[-1:]])
            self.assertEqual(list(split_shipment.pages(db, fixed=True)), [rows[:2], rows[2:4], rows[4:]])

    def test_scans_belong_to_boxes_even_when_the_order_is_the_same(self):
        for fixed in (False, True):
            with self.subTest(fixed=fixed), patch.object(split_shipment, "report") as send:
                items = split_shipment.exercise("local", fixed)
                turntable, speakers = items["Turntable"][0], items["Speakers"][0]
                self.assertNotEqual(turntable, speakers)
                batches = [args[3] for args, _ in send.call_args_list if args[2] == "carrier-scan"]
                self.assertEqual(batches, [[turntable, turntable]] + ([[speakers]] if fixed else []))


class RunnerTests(unittest.TestCase):
    def test_select_only_named_cases_and_use_a_short_window(self):
        pipelines = incidents.configuration(["split-shipment"])["pipelines"]
        self.assertEqual([p["name"] for p in pipelines], ["split-shipment"])
        self.assertEqual(pipelines[0]["max_seconds_to_reach_end"], 2)
        with self.assertRaisesRegex(ValueError, "unknown incident"):
            incidents.configuration(["unknown"])

    def test_an_extra_duplicate_cannot_cover_a_missing_report(self):
        with patch.object(split_shipment, "report"):
            first, second = incidents.exercise("local", incidents.configuration(["split-shipment"]), False)
        self.assertEqual(first.mask, f"{7:#034b}")
        self.assertEqual(second.mask, f"{3:#034b}")
        self.assertEqual(second.missing, ("carrier-scan",))
        with TemporaryDirectory() as tmp:
            log = Path(tmp) / "nomarch.log"
            log.write_text(f"INFO {first.line()}\n" * 2)
            with self.assertRaisesRegex(RuntimeError, "Received"):
                incidents.verify(log, [first, second])
