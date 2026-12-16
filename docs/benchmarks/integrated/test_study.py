"""Guard against a change in workload, binary, order or process outcome."""

from collections import Counter
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from run import (BASE, CASES, COMMON, REVISIONS, ROUNDS, build_hashes, check_binaries,
                 engine, prepare, sequence, variants)
from summarize import MEASURES, check, pairs, read


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def samples():
    for n in ROUNDS:
        for case, build in sequence(n):
            data = {k: str(v) for k, v in CASES[case]._asdict().items()}
            data.update({key: "100" for key in MEASURES})
            yield dict(round=str(n), case=case, build=build, **data, shutdown_stderr="0",
                       requests_sha256=digest(case),
                       binary_sha256=digest("published" if build == "repeat" else build))


class StudyTrials(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.manifest = self.directory / "builds.txt"
        self.manifest.write_text("".join(f"{k} {rev} {digest(k)}\n" for k, rev in REVISIONS.items()))
        for k in REVISIONS:
            (self.directory / k).write_text(k)

    def test_rejects_swapped_binaries_and_stale_or_incomplete_manifest(self):
        self.assertEqual(set(check_binaries(self.directory)), set(REVISIONS))
        (self.directory / "settings").write_text("published")
        (self.directory / "published").write_text("settings")
        with self.assertRaisesRegex(ValueError, "binary does not match"):
            check_binaries(self.directory)
        manifest = self.manifest.read_text()
        for broken in (manifest.replace(REVISIONS["settings"], REVISIONS["published"]),
                       manifest.replace(digest("settings"), digest("published")),
                       manifest.split("\n", 1)[1], manifest * 2):
            self.manifest.write_text(broken)
            with self.assertRaises(ValueError):
                build_hashes(self.manifest)

    def test_rejects_systematic_swap_in_raw_trials(self):
        rows = list(samples())
        for row in rows:
            if row["build"] in ("published", "repeat"):
                row["binary_sha256"] = digest("settings")
            elif row["build"] == "settings":
                row["binary_sha256"] = digest("published")
        with self.assertRaisesRegex(ValueError, "binary_sha256"):
            check(rows, self.manifest)

    def test_rotation_balances_pair_order_and_neighbors(self):
        for case in CASES:
            orders = [[tag for item, tag in sequence(n) if item == case] for n in ROUNDS]
            for order in orders:
                self.assertCountEqual(order, variants(case))
                self.assertEqual("ancestor" in order, case in COMMON)
            for slots in zip(*orders):
                self.assertEqual(set(Counter(slots).values()), {3})
            neighbors = Counter((a, b) for order in orders for a, b in zip(order, order[1:]))
            self.assertEqual(len(neighbors), 12)
            for (a, b), total in neighbors.items():
                self.assertEqual(total, 3)
                self.assertEqual(sum(o.index(a) < o.index(b) for o in orders), 6)

    def test_rejects_incorrect_runner_before_import(self):
        local = self.directory / "compare.py"
        local.write_text("raise AssertionError('unverified source ran')\n")
        with patch("run.LOCAL_RUNNER", local), patch("run.subprocess.check_output") as git:
            git.return_value = local.read_bytes()
            with self.assertRaisesRegex(ValueError, "runner digest"):
                engine()
            git.side_effect = FileNotFoundError
            with self.assertRaisesRegex(RuntimeError, "edb7d3b"):
                engine()

    def test_explicit_runner_uses_only_the_supplied_file(self):
        custom = self.directory / "variant.py"
        custom.write_text("label = 'variant'\n")
        with patch("run.subprocess.check_output") as git:
            self.assertEqual(engine(custom).label, "variant")
            git.assert_not_called()

    def test_request_counts_and_fingerprints_match_the_recording(self):
        runner = engine()
        recorded = {(r["case"], r["requests_sha256"]) for r in read(BASE / "trials.csv")}
        fingerprints = {}
        for case, spec in CASES.items():
            options, bodies, expected, signature = prepare(runner, spec, "0", Path("ancestor"))
            self.assertIsInstance(bodies, tuple)
            self.assertTrue(all(isinstance(body, bytes) for body in bodies))
            self.assertTrue(options.align)
            self.assertIsNone(options.logging)
            self.assertEqual((len(bodies), len(expected)), (spec.posts, spec.events))
            fingerprints[case] = signature
        self.assertEqual(set(fingerprints.items()), recorded)
        self.assertEqual(len(set(fingerprints.values())), len(CASES))

    def test_summary_compares_matching_rounds(self):
        rows = list(samples())
        for row in rows:
            if row["build"] == "candidate":
                row["p95_ms"] = str(100 - int(row["round"]))
        check(rows, self.manifest)
        for case in CASES:
            before, after, change, _, _, count, _, _ = pairs(rows, case, "published", "candidate", "p95_ms")
            self.assertEqual((before, after, count), (100, 93.5, 12))
            self.assertAlmostEqual(change, -6.5)

    def test_rejects_incomplete_changed_or_invalid_trials(self):
        rows = list(samples())
        next(r for r in rows if r["build"] == "ancestor")["shutdown_stderr"] = "1"
        check(rows, self.manifest)
        for invalid in (rows[1:], rows * 2, rows[::-1]):
            with self.assertRaises(ValueError):
                check(invalid, self.manifest)
        repeated = next(i for i, row in enumerate(rows) if row["build"] == "repeat")
        for key, value in (("mode", "missing-data"), ("posts", "1"), ("shutdown_stderr", "1"),
                           ("p95_ms", "nan"), ("writes", "0"), ("idle_KiB", "101"),
                           ("requests_sha256", digest("different")), ("binary_sha256", digest("different"))):
            broken = rows.copy()
            broken[repeated] = dict(rows[repeated], **{key: value})
            with self.subTest(field=key), self.assertRaises(ValueError):
                check(broken, self.manifest)


if __name__ == "__main__":
    unittest.main()
