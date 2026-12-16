"""Check preview identities and distinguish a failed read from a confirmed absence."""

from copy import deepcopy
from pathlib import Path
import json
import unittest

from audit import audit, exit_status, load, unique
from run import observations


HERE = Path(__file__).resolve().parent


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.plan = load(HERE / "plan.json")
        self.snapshot = load(HERE / "responses.json")
        self.reads = self.snapshot["responses"]

    def check(self, name):
        return audit(self.plan, self.snapshot)[name]

    def test_job_and_namespace_results_are_independent(self):
        findings = audit(self.plan, self.snapshot)
        self.assertEqual([row.status for row in findings.values()],
                         ["OK", "MISMATCH", "OK", "OK", "MISMATCH", "UNKNOWN"])
        cases = observations(load(HERE / "jobs.json"), findings)
        self.assertEqual(cases["review-73"]["preview-workflow"], {"close-seen"})
        self.assertEqual(cases["review-73"]["preview-state"],
                         {"close-seen", "observed", "old-uid-gone", "name-as-planned"})
        self.assertEqual(cases["review-72"]["preview-state"], {"close-seen", "observed"})
        self.assertEqual(cases["review-75"]["preview-state"], {"close-seen", "observed", "old-uid-gone"})
        self.assertEqual(cases["review-76"]["preview-state"], {"close-seen"})
        self.assertTrue(all("job-succeeded" in pair["preview-workflow"]
                            for name, pair in cases.items() if name != "review-73"))

    def test_unknown_takes_precedence_over_mismatch(self):
        findings = audit(self.plan, self.snapshot)
        self.assertEqual(exit_status(findings), 2)
        findings.pop("review-76")
        self.assertEqual(exit_status(findings), 1)
        findings.pop("review-72")
        findings.pop("review-75")
        self.assertEqual(exit_status(findings), 0)

    def test_only_an_exact_status_confirms_a_free_name(self):
        reference = self.reads["review-71"]
        for update in ({"code": 404.0}, {"reason": "Forbidden"}, {"status": "Success"}, {"kind": "Namespace"},
                       {"apiVersion": "apps/v1"}, {"details": None}, {"details": {}},
                       {"details": {"name": "review-71", "kind": "pods"}},
                       {"details": {"name": "review-71", "kind": "namespaces", "group": "other"}},
                       {"details": {"name": "review-73", "kind": "namespaces"}}):
            with self.subTest(update=update):
                self.reads["review-71"] = dict(reference, body={**reference["body"], **update})
                self.assertEqual(self.check("review-71").status, "UNKNOWN")

    def test_missing_or_failed_read_never_proves_deletion(self):
        response = self.reads.pop("review-71")
        self.assertFalse(self.check("review-71").observed)
        for value in (None, False, [], {}, {"http": 404}, {"http": 404, "body": "Not Found"},
                      *(dict(response, http=code) for code in (200, 401, 403, 404.0, "404", 429, 500))):
            with self.subTest(value=value):
                self.reads["review-71"] = value
                self.assertEqual(self.check("review-71").status, "UNKNOWN")

    def test_same_name_different_uid_only_matches_the_expected_replacement(self):
        meta = self.reads["review-74"]["body"]["metadata"]
        self.assertTrue(self.check("review-74").as_planned)
        meta["uid"] = self.plan["previews"]["review-74"]["retire_uid"]
        self.assertFalse(self.check("review-74").old_gone)
        meta["uid"] = "825cc88c-ba9d-4651-bc5a-9a86ab9817b1"
        self.assertTrue(self.check("review-74").old_gone)
        self.assertEqual(self.check("review-74").status, "MISMATCH")
        self.plan["previews"]["review-74"]["replacement_uid"] = None
        self.assertEqual(self.check("review-74").status, "MISMATCH")

    def test_a_terminating_replacement_is_not_active(self):
        body = self.reads["review-74"]["body"]
        body["status"]["phase"] = "Terminating"
        self.assertFalse(self.check("review-74").as_planned)
        body["status"]["phase"] = "Active"
        body["metadata"]["deletionTimestamp"] = "2026-04-02T12:05:40Z"
        self.assertTrue(self.check("review-74").old_gone)
        self.assertFalse(self.check("review-74").as_planned)

    def test_a_bad_object_cannot_satisfy_a_reopened_preview(self):
        body = self.reads["review-74"]["body"]
        initial = deepcopy(body["metadata"])
        foreign = self.plan["previews"]["review-71"]["retire_uid"]
        for update in ({"name": "review-71"}, {"namespace": "default"}, {"uid": ""}, {"uid": "bad"},
                       {"uid": foreign}, {"creationTimestamp": "?"}, {"creationTimestamp": "2026-04-02T12:06:01Z"}):
            with self.subTest(update=update):
                body["metadata"] = {**initial, **update}
                self.assertFalse(self.check("review-74").observed)
        body["metadata"] = dict(initial, creationTimestamp="2026-04-02T12:05:00Z")
        self.assertTrue(self.check("review-74").as_planned)
        for update in ({"kind": "NamespaceList"}, {"status": None}, {"status": {"phase": "Unknown"}}):
            with self.subTest(update=update):
                self.reads["review-74"]["body"] = {**body, **update}
                self.assertFalse(self.check("review-74").observed)

    def test_snapshot_must_cover_the_intended_cluster_and_interval(self):
        for changes in ({"cluster": "elsewhere"}, {"observed_at": "2026-04-02T12:04:59Z"},
                        {"observed_at": "2026-04-02"}, {"responses": {"unplanned": {}}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                audit(self.plan, {**self.snapshot, **changes})

    def test_ambiguous_names_or_reused_uids_are_invalid(self):
        name = "review-74"
        spec = self.plan["previews"][name]
        for value in (spec["retire_uid"], self.plan["previews"]["review-72"]["retire_uid"],
                      "not-a-uid", "00000000-0000-0000-0000-000000000000", []):
            with self.subTest(uid=value), self.assertRaises(ValueError):
                spec["replacement_uid"] = value
                audit(self.plan, self.snapshot)
        with self.assertRaises(ValueError):
            json.loads('{"review-74": {}, "review-74": {}}', object_pairs_hook=unique)


if __name__ == "__main__":
    unittest.main()
