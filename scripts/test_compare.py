import io
import json
from types import SimpleNamespace
import unittest

from compare import counts, services, verify, workload


FIRST = b"00000000-0000-4000-8000-000000000001"
SECOND = b"00000000-0000-4000-8000-000000000002"
EXPECTED = {FIRST, SECOND}
PREFIX = b"[2026-01-01T00:00:00Z INFO  nomarch::processor] "


def report(event, *, upstream=False, missing=False):
    if missing:
        action = b"did not complete"
        mask = 1
    else:
        action = b"completed"
        mask = 3
    width = "#018b" if upstream else "#034b"
    suffix = b' missing ["b"]' if missing and not upstream else b""
    return (
        PREFIX + b"event id " + event + b" " + action + b' pipeline "active" : '
        + format(mask, width).encode() + suffix + b"\n"
    )


def upstream_summary(*, expired=0, added=0, updated=0):
    return (
        PREFIX + f'expired {expired} events, added {added} events, '
        f'updated {updated} events for pipeline "active"\n'.encode()
    )


def fork_summary(*, added=0, updated=0, completed=0, expired=0, incomplete=0, suppressed=0):
    return (
        PREFIX + f'pipeline "active": added {added}, updated {updated}, '
        f'completed {completed}, expired {expired}, incomplete {incomplete}, '
        f'suppressed {suppressed}\n'.encode()
    )


class VerifyTests(unittest.TestCase):
    def check_log(self, mode, log, *, end_offset=None):
        stream = io.BytesIO(log)
        verify(stream, mode, EXPECTED, len(log) if end_offset is None else end_offset)

    def test_upstream_complete_with_split_expiries(self):
        log = (
            upstream_summary(added=2)
            + report(SECOND, upstream=True)
            + upstream_summary(expired=1)
            + report(FIRST, upstream=True)
            + upstream_summary(expired=1)
        )
        self.check_log("shuffled", log)

    def test_fork_complete_with_split_expiries(self):
        log = (
            report(FIRST) + fork_summary(added=1, updated=1, completed=1)
            + report(SECOND) + fork_summary(added=1, updated=1, completed=1, expired=1)
            + fork_summary(expired=1)
        )
        self.check_log("complete", log)

    def test_upstream_missing(self):
        log = (
            upstream_summary(added=2)
            + report(FIRST, upstream=True, missing=True)
            + report(SECOND, upstream=True, missing=True)
            + upstream_summary(expired=2)
        )
        self.check_log("missing", log)

    def test_fork_missing(self):
        log = (
            fork_summary(added=2)
            + report(FIRST, missing=True)
            + report(SECOND, missing=True)
            + fork_summary(expired=2, incomplete=2)
        )
        self.check_log("missing", log)

    def test_startup_ingest_suppresses_losses(self):
        cases = {
            "upstream": upstream_summary(added=2) + upstream_summary(expired=2),
            "fork": fork_summary(added=2) + fork_summary(expired=2, suppressed=2),
        }
        for binary, log in cases.items():
            with self.subTest(binary=binary):
                self.check_log("ingest", log)

    def test_expiry_must_come_from_the_active_pipeline(self):
        cases = {
            "upstream": report(FIRST, upstream=True) + report(SECOND, upstream=True)
            + upstream_summary(expired=2).replace(b'"active"', b'"idle"'),
            "fork": report(FIRST) + report(SECOND)
            + fork_summary(added=2, updated=2, completed=2)
            + fork_summary(expired=2).replace(b'"active"', b'"idle"'),
            "unrelated log": report(FIRST) + report(SECOND)
            + fork_summary(added=2, updated=2, completed=2)
            + PREFIX + b"another task expired 2 items\n",
        }
        for source, log in cases.items():
            with self.subTest(source=source), self.assertRaises(RuntimeError):
                self.check_log("complete", log)

    def test_rejects_wrong_expiry_count(self):
        reports = report(FIRST) + report(SECOND)
        for count in (1, 3):
            with self.subTest(count=count), self.assertRaises(RuntimeError):
                self.check_log("complete", reports + fork_summary(
                    added=2, updated=2, completed=2, expired=count,
                ))

    def test_rejects_wrong_mask(self):
        mask = format(3, "#034b").encode()
        wrong = format(1, "#034b").encode()
        log = (
            report(FIRST).replace(mask, wrong) + report(SECOND)
            + fork_summary(added=2, updated=2, completed=2, expired=2)
        )
        with self.assertRaises(RuntimeError):
            self.check_log("complete", log)

    def test_rejects_duplicate_and_missing_records(self):
        cases = {
            "duplicate": report(FIRST) + report(SECOND) + report(SECOND),
            "missing": report(FIRST),
        }
        for error, records in cases.items():
            with self.subTest(error=error), self.assertRaises(RuntimeError):
                self.check_log("complete", records + fork_summary(
                    added=2, updated=2, completed=2, expired=2,
                ))

    def test_rejects_wrong_missing_service_name(self):
        log = (
            report(FIRST, missing=True).replace(b'["b"]', b'["a"]')
            + report(SECOND, missing=True)
            + fork_summary(added=2, expired=2, incomplete=2)
        )
        with self.assertRaises(RuntimeError):
            self.check_log("missing", log)

    def test_fork_ingest_requires_suppression_count(self):
        log = fork_summary(added=2) + fork_summary(expired=2, suppressed=1)
        with self.assertRaises(RuntimeError):
            self.check_log("ingest", log)

    def test_rejects_any_ingest_uuid_report(self):
        for missing in (True, False):
            with self.subTest(missing=missing), self.assertRaises(RuntimeError):
                self.check_log("ingest", report(FIRST, missing=missing)
                               + fork_summary(added=2, expired=2, suppressed=2))

    def test_rejects_truncated_data_and_split_line_at_boundary(self):
        log = fork_summary(added=2) + fork_summary(expired=2, suppressed=2)
        for offset in (len(log) - 1, len(log) + 1):
            with self.subTest(offset=offset), self.assertRaises(RuntimeError):
                self.check_log("ingest", log, end_offset=offset)


class VariedMaskTests(unittest.TestCase):
    def test_onboarding_only_varies_the_optional_email(self):
        bodies, expected = workload(SimpleNamespace(mode="onboarding", events=10, batch=4))
        self.assertCountEqual(expected.values(), [3, 11] * 5)
        self.assertEqual(counts("onboarding", expected), (25, 0, 10, 0))
        self.assertEqual([json.loads(body)["service"] for body in bodies],
                         ["workspace-created"] * 3 + ["schema-ready"] * 3 + ["welcome-email"] * 2)

    def test_observations_match_the_verified_masks(self):
        for mode, successes, variants in (("onboarding", 0, 2), ("optional", 0, 256),
                                         ("fanout", 0, 511), ("mixed", 7000, 512)):
            with self.subTest(mode=mode):
                args = SimpleNamespace(mode=mode, events=10001, batch=137)
                bodies, expected = workload(args)
                bits = {name: 1 << i for i, (name, _) in enumerate(services(mode))}
                seen, total, committing = {}, 0, False
                for body in bodies:
                    data = json.loads(body)
                    self.assertEqual(data["pipeline"], "active")
                    name = data["service"]
                    if name == "commit":
                        committing = True
                    self.assertFalse(committing and name != "commit")
                    self.assertTrue(1 <= len(data["events"]) <= args.batch)
                    for event in data["events"]:
                        key = event.encode()
                        self.assertFalse(seen.get(key, 0) & bits[name])
                        self.assertTrue(bits[name] == 1 or key in seen)
                        seen[key] = seen.get(key, 0) | bits[name]
                        total += 1
                self.assertEqual(seen, expected)
                self.assertEqual(len(set(seen.values())), variants)
                self.assertEqual(counts(mode, expected), (total, successes, args.events - successes, 0))

    def test_mixed_requires_the_right_mask_for_each_uuid(self):
        expected = {FIRST: 7, SECOND: 5}
        a = report(FIRST).replace(f"{3:#034b}".encode(), f"{7:#034b}".encode())
        b = report(SECOND, missing=True).replace(f"{1:#034b}".encode(), f"{5:#034b}".encode())
        b = b.replace(b'["b"]', b'["commit"]')
        summary = fork_summary(added=2, updated=3, completed=1, expired=2, incomplete=1)
        valid = a + b + summary
        verify(io.BytesIO(valid), "mixed", expected, len(valid))
        for log in (
            b + b + summary, a + summary, a + b.replace(b'["commit"]', b'["trace"]') + summary,
            a + b.replace(f"{5:#034b}".encode(), b"0b101") + summary,
            valid.replace(b"updated 3", b"updated 2"),
            a + b + upstream_summary(added=2, updated=3, expired=2),
        ):
            with self.subTest(log=log), self.assertRaises(RuntimeError):
                verify(io.BytesIO(log), "mixed", expected, len(log))

    def test_fanout_preserves_missing_service_order(self):
        expected = {FIRST: 1023 ^ 2 ^ 512}
        record = (PREFIX + b"event id " + FIRST + b' did not complete pipeline "active" : '
                  + f"{expected[FIRST]:#034b}".encode() + b' missing ["validate", "dispatch"]\n')
        log = record + fork_summary(added=1, updated=7, expired=1, incomplete=1)
        verify(io.BytesIO(log), "fanout", expected, len(log))
        swapped = log.replace(b'"validate", "dispatch"', b'"dispatch", "validate"')
        with self.assertRaises(RuntimeError):
            verify(io.BytesIO(swapped), "fanout", expected, len(swapped))


if __name__ == "__main__":
    unittest.main()
