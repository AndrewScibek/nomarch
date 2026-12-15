"""Check the recorded trials and the invariants that make pairs comparable."""

from collections import Counter
from functools import lru_cache
from io import BytesIO
import itertools
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

import measure
import native
import native_summary
import summarize

HERE = Path(__file__).resolve().parent


class TrialChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hashes = measure.manifest(HERE / "builds.txt")

    def test_duplicate_or_incorrect_manifest(self):
        names = list(measure.REVISION)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "builds.txt"
            text = (HERE / "builds.txt").read_text()
            for bad in (text + text, text.splitlines()[0], text.replace(names[0], "other"),
                        text.replace(self.hashes[names[1]], self.hashes[names[0]]),
                        text.replace(measure.REVISION[names[1]], "0" * 40)):
                path.write_text(bad)
                with self.assertRaises(ValueError):
                    measure.manifest(path)

    def test_identical_input_format_and_unique_ids(self):
        for policy, case in measure.SCENARIOS:
            width, tags = measure.INPUTS[case]
            expected = list(measure.bodies(case))
            requests = native.requests_for(policy, case)
            first = list(itertools.islice(requests, measure.POSTS))
            self.assertEqual(first, expected)
            last = next(itertools.islice(requests, native.post_count(policy, case) - measure.POSTS - 1, None))
            self.assertEqual(len(first[0]), len(last))
            self.assertLessEqual(len(last), 512 * 1024)
            end = width * native.post_count(policy, case)
            self.assertLessEqual(end, 100000)
            for msg, start in ((first[0], 1), (last, end - width + 1)):
                body = json.loads(msg)
                self.assertEqual([UUID(s).int for s in body["events"]], list(range(start, start + width)))
                self.assertEqual(body.get("meta"), tags)
                self.assertEqual("meta" in body, tags is not None)
                self.assertEqual((body["pipeline"], body["service"]), ("p", "a"))

    def test_balanced_orders(self):
        for policy, case in measure.SCENARIOS:
            for tool in measure.TOOLS:
                pairs = Counter(tuple(b for p, c, b in measure.plan(n, tool)
                                      if (p, c) == (policy, case)) for n in measure.ROUNDS)
                self.assertEqual(pairs, {("control", "candidate"): 3, ("candidate", "control"): 3})
            orders = Counter(tuple(b for p, c, b in native.order(n)
                                   if (p, c) == (policy, case)) for n in native.NATIVE_ROUNDS)
            self.assertEqual(orders, {seq: 2 for seq in itertools.permutations(("candidate", "control", "repeat"))})

    def test_memcheck_requires_clean_result(self):
        heap = "total heap usage: 1,211 allocs, 1,100 frees, 15,196 bytes allocated\n"
        self.assertEqual(measure.profile("memcheck", heap + "ERROR SUMMARY: 0 errors"),
                         [1211, 1100, 15196, ""])
        for bad in ("", heap, heap + "ERROR SUMMARY: 2 errors"):
            with self.assertRaises(ValueError):
                measure.profile("memcheck", bad)
        self.assertEqual(measure.profile("cachegrind", "I   refs:   89,000"), ["", "", "", 89000])

    def test_profiles(self):
        rows = summarize.read(HERE / "trials.csv")
        summarize.check(rows, self.hashes)
        self.assertEqual(len(rows), 480)
        self.assertEqual(sum(int(r["checkins"]) for r in rows), 300288)
        for key, wrong in (("posts", "9"), ("body_bytes", "0"), ("checkins", "0"),
                           ("instructions", "1"), ("allocations", "0"), ("frees", "99999999999"),
                           ("sha256", "bad"), ("case", "invalid")):
            with self.subTest(field=key), self.assertRaises(ValueError):
                summarize.check([dict(rows[0], **{key: wrong})] + rows[1:], self.hashes)
        for bad in (rows[1:], rows[::-1], rows + rows[:1]):
            with self.assertRaises(ValueError):
                summarize.check(bad, self.hashes)

    def test_native(self):
        rows = native_summary.read(HERE / "native.csv")
        # Regenerate all payloads once for this test, even when corrupting many rows.
        with patch.object(native_summary, "expected_work", lru_cache(None)(native_summary.expected_work)):
            native_summary.check(rows, self.hashes)
            self.assertEqual(len(rows), 720)
            self.assertEqual(sum(int(r["posts"]) for r in rows), 877824)
            self.assertEqual(sum(int(r["checkins"]) for r in rows), 18434304)
            i = next(i for i, r in enumerate(rows) if r["build"] == "repeat" and int(r["metadata_lines"]))
            for key, wrong in (("posts", "9"), ("body_bytes", "0"), ("checkins", "0"),
                               ("cpu_ns", "0"), ("p95_ns", "0"), ("p99_ns", rows[i]["send_ns"] + "1"),
                               ("policy", "off"), ("requests_sha256", "bad"), ("metadata_lines", "0"),
                               ("metadata_bytes", "1"), ("sha256", self.hashes["candidate"])):
                damaged = rows.copy()
                damaged[i] = dict(rows[i], **{key: wrong})
                with self.subTest(field=key), self.assertRaises(ValueError):
                    native_summary.check(damaged, self.hashes)
            for bad in (rows[1:], rows[::-1], rows + rows[:1]):
                with self.assertRaises(ValueError):
                    native_summary.check(bad, self.hashes)

    def test_exact_log_output(self):
        requests = list(measure.bodies("short"))[:2]
        lines = [b"prefix event ids " + line for line in native.batch_output(requests, "on", "short")]
        tick = b'pipeline "p": added 2, updated 0, completed 2, expired 0, incomplete 0, suppressed 0\n'
        good = b"".join(lines) + tick
        self.assertEqual(native.verify(BytesIO(good), requests, "on", "short"), (2, len(good) - len(tick)))
        self.assertEqual(native.verify(BytesIO(tick), requests, "mixed", "short"), (0, 0))
        for bad in (good.replace(b"unit", b"omit"), lines[0] * 2 + tick, lines[0] + tick,
                    good[:-1], good + b" event id 1 completed\n", good.replace(b"added 2", b"added 1")):
            with self.assertRaises(ValueError):
                native.verify(BytesIO(bad), requests, "on", "short")
        with self.assertRaises(ValueError):
            native.verify(BytesIO(good), requests, "off", "short")


if __name__ == "__main__":
    unittest.main()
