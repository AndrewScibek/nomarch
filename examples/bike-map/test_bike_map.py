"""Exercise CronJob attribution and independent evidence for a published map."""

from copy import deepcopy
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

import audit
import run


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.plan = run.read("plan.json")
        self.snapshot = run.read("jobs.json")
        self.jobs = self.snapshot["items"]

    def test_repeated_slot_and_missing_slot_cancel_out_in_the_total(self):
        result = audit.group(self.plan, self.snapshot)
        self.assertEqual([sum(jobs.values()) for jobs in result.values()], [1, 0, 2, 1])

    def test_typed_job_list_and_explicit_offset(self):
        self.snapshot.update(kind="JobList", apiVersion="batch/v1")
        for job in self.jobs:
            del job["kind"], job["apiVersion"]
        self.jobs[0]["metadata"]["annotations"][audit.ANNOTATION] = "2026-06-07T23:00:00-09:00"
        self.assertEqual([len(j) for j in audit.group(self.plan, self.snapshot).values()], [1, 0, 2, 1])

    def test_ignore_other_controllers_and_manual_jobs(self):
        self.jobs[0]["metadata"]["namespace"] = "another"
        self.jobs[1]["metadata"]["ownerReferences"][0]["uid"] = "previous-controller"
        self.jobs[2]["metadata"]["ownerReferences"][0]["controller"] = False
        del self.jobs[3]["metadata"]["ownerReferences"]
        self.assertFalse(any(audit.group(self.plan, self.snapshot).values()))

    def test_no_guessing_from_creation_time_or_job_name(self):
        metadata = self.jobs[0]["metadata"]
        metadata["creationTimestamp"] = self.plan["slots"][0]
        del metadata["annotations"]
        with self.assertRaisesRegex(ValueError, "scheduled-timestamp"):
            audit.group(self.plan, self.snapshot)

    def test_duplicate_uid_or_planned_instant_is_ambiguous(self):
        self.jobs.append(deepcopy(self.jobs[0]))
        with self.assertRaisesRegex(ValueError, "Job UID"):
            audit.group(self.plan, self.snapshot)
        self.jobs.pop()
        self.plan["slots"].append("2026-06-08T09:00:00+01:00")
        with self.assertRaisesRegex(ValueError, "scheduled minute"):
            audit.group(self.plan, self.snapshot)

    def test_strict_check_rejects_partial_or_ambiguous_input(self):
        for changes in (dict(metadata={"continue": "more"}), dict(metadata={"continue": 0}),
                        dict(metadata={"remainingItemCount": 2}), dict(apiVersion="other/v1")):
            with self.assertRaises(ValueError):
                audit.group(self.plan, dict(self.snapshot, **changes))
        conditions = self.jobs[0]["status"]["conditions"]
        for conflict in ("Complete", "Failed", "FailureTarget"):
            conditions[1:] = [{"type": conflict, "status": "True"}]
            with self.assertRaises(ValueError):
                audit.group(self.plan, self.snapshot)

    def test_cli_distinguishes_slot_mismatch_from_unusable_input(self):
        def check():
            return subprocess.run(
                [sys.executable, "-B", run.HERE / "audit.py", run.HERE / "plan.json", "-", "--strict"],
                input=json.dumps(self.snapshot), text=True, capture_output=True, timeout=5,
            )

        self.assertEqual(check().returncode, 1)
        self.jobs[1]["metadata"]["annotations"][audit.ANNOTATION] = self.plan["slots"][1]
        self.assertEqual(check().returncode, 0)
        self.jobs[0]["status"]["conditions"][0]["type"] = "SuccessCriteriaMet"
        self.assertEqual(check().returncode, 1)
        self.snapshot["metadata"] = {"continue": "second-page"}
        self.assertEqual(check().returncode, 2)


class MapTests(unittest.TestCase):
    def test_changing_the_other_duplicate_is_visible_even_if_the_slot_passes(self):
        snapshot = run.read("jobs.json")
        groups = audit.group(run.read("plan.json"), snapshot)
        names = {job["metadata"]["uid"]: job["metadata"]["name"] for job in snapshot["items"]}
        maps = run.read("maps.json")
        samples = {item["job"]: json.dumps(item) for item in maps}
        run.verify_samples(groups, names, samples)
        early = maps[1]
        samples[early["job"]] = json.dumps(dict(early, observed=maps[2]["observed"]))
        with self.assertRaisesRegex(RuntimeError, "bike-map-2"):
            run.verify_samples(groups, names, samples)

    def test_require_the_right_job_station_and_sample(self):
        sample = run.read("maps.json")[0]
        uid, at = sample["job"], sample["observed"]
        self.assertTrue(run.fresh(json.dumps(dict(sample, bikes=0)), uid, at))
        for changes in (dict(job="other"), dict(station="Elsewhere"), dict(observed="wrong"),
                        dict(observed="2026-06-08T07:45:00Z"), dict(bikes=True), dict(bikes=-1)):
            self.assertFalse(run.fresh(json.dumps(dict(sample, **changes)), uid, at))
        for data in (None, b"{", b"[]", b"null", b"\xff"):
            self.assertFalse(run.fresh(data, uid, at))

    def test_completion_of_one_job_cannot_validate_the_other_jobs_map(self):
        maps = run.read("maps.json")
        groups = audit.group(run.read("plan.json"), run.read("jobs.json"))
        at = "2026-06-08T08:30:00Z"
        early, current = groups[at]
        with patch.object(run, "report") as send, patch.object(run, "fetch") as fetch:
            # The first Job finished with stale data. Only the second has a fresh artifact.
            fetch.side_effect = lambda _, path: next(json.dumps(item) for item in maps
                                                    if path == "/maps/" + item["job"])
            for done in (False, True):
                groups[at][current] = done
                slots, _, _ = run.observe("local", {at: groups[at]}, 0)
                hits = [args[3] for args, _ in send.call_args_list if args[2] == "fresh-map"]
                self.assertEqual(hits, [[slots[at]]] if done else [])
                self.assertEqual(fetch.call_args_list[0].args[1], "/maps/" + early)
                send.reset_mock()
                fetch.reset_mock()


if __name__ == "__main__":
    unittest.main()
