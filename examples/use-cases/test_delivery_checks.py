"""Exercise the same checks used by the local demo and manual CI jobs."""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch
import uuid

import ci_shards
import config_reload
import github_shards


class TestMatrix(unittest.TestCase):
    def test_bad_discovery_and_overlapping_plans_stop_before_dispatch(self):
        for module in ("test_nonexistent_nomarch_example", "test_catalog_change"):
            with self.subTest(module=module), patch.dict(ci_shards.MODULES, Exports=module):
                with self.assertRaisesRegex(ValueError, "Exports"):
                    ci_shards.plan()

    def test_equal_pass_counts_can_hide_an_entire_job(self):
        jobs = ci_shards.plan()
        expected = [test for job in jobs for test in job["tests"]]
        self.assertEqual(len(set(expected)), len(expected))
        for repeat in (True, False):
            observed = []
            for job in jobs:
                selection = "Catalog" if repeat and job["name"] == "Exports" else job["name"]
                sent = []
                matched, passed = ci_shards.run_job(
                    job, selection, lambda step, event: sent.append((step, event))
                )
                self.assertEqual(matched, selection == job["name"])
                steps = ["started", "command-passed"] + (["plan-matched"] if matched else [])
                self.assertEqual(sent, [(step, job["event"]) for step in steps])
                observed.extend(passed)
            self.assertEqual(len(observed), len(expected))
            if repeat:
                exports = next(job for job in jobs if job["name"] == "Exports")
                self.assertEqual(set(expected) - set(observed), set(exports["tests"]))
            else:
                self.assertCountEqual(observed, expected)

    def test_skipped_or_empty_tests_cannot_verify_a_plan(self):
        skipped = unittest.FunctionTestCase(lambda: self.skipTest("dependency not present"))
        for cases in ([skipped], []):
            job = {"name": "Catalog", "tests": [case.id() for case in cases], "event": "local"}
            with patch.object(unittest.TestLoader, "loadTestsFromName", return_value=unittest.TestSuite(cases)):
                seen = []
                matched, passed = ci_shards.run_job(job, "Catalog", lambda step, _: seen.append(step))
            self.assertFalse(matched)
            self.assertEqual(passed, [])
            self.assertEqual(seen, ["started", "command-passed"])

    def test_matrix_output_links_each_summary_row_to_one_job(self):
        with TemporaryDirectory() as work, patch.object(github_shards, "notify") as send:
            output, summary = Path(work) / "output", Path(work) / "summary"
            with patch.dict(os.environ, GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(summary)):
                github_shards.write_plan("600", "1")
            key, raw = output.read_text().strip().split("=", 1)
            self.assertEqual(key, "matrix")
            jobs = json.loads(raw)["include"]
            self.assertEqual([item["name"] for item in jobs], list(ci_shards.MODULES))
            ids = []
            for item in jobs:
                job = json.loads(item["plan"])
                self.assertEqual((job["name"], job["run"], job["attempt"]), (item["name"], "600", "1"))
                self.assertIn(job["event"], summary.read_text())
                ids.append(job["event"])
            self.assertEqual(len({uuid.UUID(event) for event in ids}), len(jobs))
            send.assert_called_once_with("planned", *ids)

    def test_mismatch_fails_ci_even_when_reporting_is_unavailable(self):
        exports = next(job for job in ci_shards.plan() if job["name"] == "Exports")
        blob = json.dumps(dict(exports, run="600", attempt="1"))
        with patch.dict(os.environ, SHARD_PLAN=blob, REPEAT_CATALOG="true"), \
                patch.object(github_shards, "report", side_effect=OSError) as send, \
                redirect_stdout(io.StringIO()) as output:
            with self.assertRaisesRegex(SystemExit, "do not match"):
                github_shards.check_job("600", "1")
        self.assertIn("::warning::", output.getvalue())
        self.assertEqual([args[2] for args, _ in send.call_args_list], ["started", "command-passed"])

    def test_inherited_plan_still_runs_without_adding_passes_to_an_old_attempt(self):
        job = ci_shards.plan()[0]
        blob = json.dumps(dict(job, run="600", attempt="1"))
        with patch.dict(os.environ, SHARD_PLAN=blob), patch.object(github_shards, "notify") as send, \
                patch.object(github_shards, "run_job", wraps=ci_shards.run_job) as run, \
                redirect_stdout(io.StringIO()):
            github_shards.check_job("600", "2")
            github_shards.check_job("601", "1")
        self.assertEqual(run.call_count, 2)
        send.assert_not_called()


class TestPosterService(unittest.TestCase):
    def test_readiness_is_independent_of_projection_and_reload(self):
        with TemporaryDirectory() as work:
            path = Path(work) / "poster"
            for project in (False, True):
                for reload in (False, True):
                    config_reload.publish(path, b"Sunset")
                    result = config_reload.probe(path, b"Moonrise", project=project, reload=reload)
                    self.assertEqual(result, (
                        True, b"Moonrise" if project else b"Sunset",
                        b"Moonrise" if project and reload else b"Sunset",
                    ))

    def test_no_service_claims_a_missing_http_response(self):
        with patch.object(config_reload, "fetch", return_value=None), \
                patch.object(config_reload, "report") as send:
            items = config_reload.exercise("local", fixed=True)
        events = [event for event, _ in items.values()]
        self.assertEqual(send.call_args_list, [
            call("local", "config-reload", "targeted", events),
            *(call("local", "config-reload", "file-current", [event]) for event in events),
        ])
