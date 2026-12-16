import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from audit import HERE, MAX_BYTES, audit
from replay import observations


class EncoreTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "poll.jsonl"
        self.header = {"close_ms": 50, "end_ms": 100}
        self.tap = {"id": "private-alias", "step": "received", "at_ms": 12, "song": "Firefly"}

    def capture(self, *rows, wait=0):
        self.path.write_text("".join(json.dumps(row) + "\n" for row in (self.header, *rows)),
                             encoding="utf-8")
        return audit(self.path, wait)

    def test_counted_line_total_hides_a_gap(self):
        result = audit(HERE / "show.jsonl")
        self.assertEqual((result["eligible"], result["excluded"]), (6, 1))
        self.assertEqual(sum(row["counted_lines"] for row in result["rows"]), 6)
        self.assertEqual(result["board"], {"Comet": 2, "Firefly": 1})
        self.assertEqual(result["end"], {"Comet": 2, "Firefly": 3})
        self.assertEqual(result["rows"][0]["counted_lines"], 2)
        cases = observations(result)
        self.assertEqual(cases[4]["encore-board"], {"received", "stored"})
        self.assertEqual(cases[5]["encore-board"], cases[6]["encore-board"])
        self.assertEqual(cases[5]["encore-end"], {"received", "stored", "counted"})
        self.assertEqual(cases[6]["encore-end"], {"received"})

    def test_wait_only_moves_the_display_cutoff(self):
        for wait, score in [(0, 1), (1, 2), (250, 2), (251, 3), (2000, 3)]:
            with self.subTest(wait=wait):
                result = audit(HERE / "show.jsonl", wait)
                self.assertEqual(result["eligible"], 6)
                self.assertEqual(result["board"], {"Comet": 2, "Firefly": score})
                self.assertEqual(result["end"], {"Comet": 2, "Firefly": 3})

    def test_shuffled_receipts_and_retries_use_first_timestamp(self):
        counted = {"id": self.tap["id"], "step": "counted", "at_ms": 20}
        late = dict(self.tap, id="late", at_ms=50)
        rows = [dict(counted, at_ms=98), late, counted, dict(self.tap, at_ms=65),
                dict(counted, id="late", at_ms=60), self.tap]
        result = self.capture(*rows)
        self.assertEqual(result, self.capture(*reversed(rows)))
        self.assertEqual((result["eligible"], result["excluded"]), (1, 1))
        self.assertEqual(result["board"], {"Comet": 0, "Firefly": 1})
        self.assertEqual(result["rows"][0]["board_missing"], ["stored"])
        self.assertEqual(observations(result)[1]["encore-board"], {"received", "counted"})
        self.assertNotIn("private-alias", json.dumps(result))

    def test_tied_receipts_sort_by_id_and_keep_separate_taps_for_the_same_song(self):
        result = self.capture(self.tap, dict(self.tap, id="a", song="Comet"),
                              dict(self.tap, id="x", at_ms=1))
        self.assertEqual(list(observations(result)), [1, 2, 3])
        self.assertEqual([r["first_ms"]["received"] for r in result["rows"]], [1, 12, 12])
        self.assertEqual([r["song"] for r in result["rows"]], ["Firefly", "Comet", "Firefly"])

    def test_bad_rows_cannot_turn_into_missing_workers(self):
        for row in (dict(self.tap, song="Comet"), dict(self.tap, at_ms=True),
                    dict(self.tap, at_ms=1.0), dict(self.tap, at_ms=100),
                    dict(self.tap, id=""), dict(self.tap, id="a" * 65),
                    dict(self.tap, step="counted"), dict(self.tap, extra=True),
                    {"id": "orphan", "step": "stored", "at_ms": 30},
                    {"id": self.tap["id"], "step": "stored", "at_ms": 11}):
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.capture(self.tap, row)

    def test_capture_needs_complete_time_bounds_and_an_eligible_tap(self):
        for wait in (51, -1, True, 20.5):
            with self.subTest(wait=wait), self.assertRaises(ValueError):
                self.capture(self.tap, wait=wait)
        with self.assertRaises(ValueError):
            self.capture(dict(self.tap, at_ms=50))
        self.header["close_ms"] = 101
        with self.assertRaises(ValueError):
            self.capture(self.tap)

    def test_capture_limits_include_late_taps(self):
        rows = [dict(self.tap, id=str(i)) for i in range(100)]
        self.assertEqual(self.capture(*rows)["eligible"], 100)
        with self.assertRaises(ValueError):
            self.capture(*rows, dict(self.tap, at_ms=99))
        self.path.write_bytes(b" " * (MAX_BYTES + 1))
        with self.assertRaises(ValueError):
            audit(self.path)

    def test_reject_bad_json_before_starting_the_replay(self):
        self.path.write_text(json.dumps(self.header) + '\n{"id":"private-alias","id":"other"}\n')
        for name in ("audit.py", "replay.py"):
            run = subprocess.run([sys.executable, "-B", HERE / name, self.path],
                                 capture_output=True, timeout=4)
            self.assertEqual(run.returncode, 2)
            self.assertEqual(run.stdout, b"")
            self.assertIn(b"line 2", run.stderr)
            self.assertNotIn(b"private-alias", run.stderr)


if __name__ == "__main__":
    unittest.main()
