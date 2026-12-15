"""Detect a workload, timing, binary or response change before comparing costs."""

from collections import Counter
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from run import LABELS, PERIODS, ROUNDS, SCRAPES, exercise, manifest, schedule, split
from summarize import BASE, HTTP_FIELDS, RENDER_FIELDS, check_http, check_render, compare, read


class ScrapeStudy(unittest.TestCase):
    def test_order_balances_both_builds_for_each_workload(self):
        first = Counter()
        for i in range(1, ROUNDS + 1):
            trials = list(schedule(i))
            self.assertCountEqual(trials, ((n, p, b) for n in SCRAPES for p in PERIODS for b in LABELS))
            for a, b in zip(trials[::2], trials[1::2]):
                self.assertEqual(a[:2], b[:2])
                first[a] += 1
        self.assertEqual(set(first.values()), {ROUNDS // 2})

    def test_process_cpu_must_be_present_and_advance(self):
        prefix = b"nomarch_tracked_events{pipeline=\"one\"} 42\n"
        cpu = b"\nprocess_cpu_seconds_total "
        header = b"# HELP process_cpu_seconds_total Clock."
        self.assertEqual(split(prefix + header + cpu + b"1.25\n", 1.0), (prefix, 1.25))
        for suffix in (b"", cpu + b"1.0", cpu + b"-1", cpu + b"nan", cpu + b"inf",
                       cpu + b"1.25" + cpu + b"1.25"):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                split(prefix + header + suffix, 1.0)

    def test_a_stale_rejection_or_an_unrelated_change_fails_immediately(self):
        prefix = (b'nomarch_limit_rejected_total{pipeline="first"} 0\n'
                  b'nomarch_limit_rejected_total{pipeline="last"} 0\n')
        def response(block, stamp):
            return (1, block + b"# HELP process_cpu_seconds_total Clock.\nprocess_cpu_seconds_total "
                    + str(stamp).encode() + b"\n")
        for body in (prefix, prefix.replace(b"0\n", b"1\n")):
            with (patch("run.get", side_effect=[response(prefix, 1), response(body, 2)]),
                  patch("run.clock_for", return_value=lambda: 0), patch("run.reject"),
                  self.assertRaisesRegex(ValueError, "sample changed")):
                exercise(None, 0, 2, 1, b"", "last")

    def test_manifest_requires_both_pinned_revisions_and_unique_binaries(self):
        original = (BASE / "builds.txt").read_text()
        a, b = (row.split() for row in original.splitlines())
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "builds.txt"
            for broken in (original + original, original.splitlines()[0],
                           original.replace(a[1], b[1]), original.replace(b[2], a[2])):
                path.write_text(broken)
                with self.assertRaises(ValueError):
                    manifest(path)

    def test_saved_http_trials_require_the_same_requests_and_pipeline_outputs(self):
        rows = read(BASE / "http.csv", HTTP_FIELDS)
        builds = manifest(BASE / "builds.txt")
        check_http(rows, builds)
        for broken in (rows[1:], rows[::-1], rows * 2):
            with self.assertRaises(ValueError):
                check_http(broken, builds)
        for key, value in (("period", "-1"), ("rejections", "999"), ("scrapes", "0"),
                           ("pipeline_sha256", "0" * 64), ("last_sha256", "1" * 64),
                           ("binary_sha256", rows[1]["binary_sha256"]), ("get_cpu_us", "nan"),
                           ("total_cpu_us", "0.001"), ("p95_us", "0.001"), ("end_KiB", "-1")):
            bad = rows.copy()
            bad[0] = dict(rows[0], **{key: value})
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_http(bad, builds)

    def test_renderer_rejects_missing_pairs_and_wrong_counts(self):
        rows = read(BASE / "render.csv", RENDER_FIELDS)
        check_render(rows)
        for bad in (rows[:-1], rows[::-1], [dict(rows[0], iterations="1")] + rows[1:],
                    [dict(rows[0], reuse_ns="0")] + rows[1:]):
            with self.assertRaises(ValueError):
                check_render(bad)

    def test_comparison_uses_each_matched_pair(self):
        a, b, change, lower, difference = compare([(100, 50), (200, 250), (1000, 500)])
        self.assertEqual((a, b, change, lower, difference), (200, 250, -50, 2, -50))


if __name__ == "__main__":
    unittest.main()
