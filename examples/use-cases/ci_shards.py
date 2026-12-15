"""Compare the tests that actually passed with the plan for each CI job."""

import unittest
import uuid

from report import report


MODULES = {
    "Catalog": "test_catalog_change",
    "Exports": "test_saas_export",
    "Backup": "test_scheduled_backup",
}


def test_ids(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from test_ids(test)
        else:
            yield test.id()


def plan():
    jobs = []
    assigned = set()
    for name, module in MODULES.items():
        loader = unittest.TestLoader()
        suite = loader.loadTestsFromName(module)
        if loader.errors:
            raise ValueError(f"{name} could not discover tests in {module}")
        expected = sorted(test_ids(suite))
        if not expected or len(set(expected)) != len(expected):
            raise ValueError(f"{name} needs a nonempty plan of distinct tests")
        if assigned.intersection(expected):
            raise ValueError(f"{name} repeats a test already assigned to another job")
        assigned.update(expected)
        jobs.append({"name": name, "event": str(uuid.uuid4()), "tests": expected})
    return jobs


class Passes(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.passed = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.append(test.id())


def run_job(job, selection, check_in):
    check_in("started", job["event"])
    suite = unittest.TestLoader().loadTestsFromName(MODULES[selection])
    result = Passes()
    suite.run(result)
    if not result.wasSuccessful():
        for _, error in result.errors + result.failures:
            print(error)
        raise RuntimeError(f"Test command failed for {job['name']}")
    check_in("command-passed", job["event"])
    # A successful command can run the wrong tests, skip cases or run no tests.
    matched = (bool(job["tests"]) and result.testsRun == len(job["tests"])
               and sorted(result.passed) == job["tests"])
    if matched:
        check_in("plan-matched", job["event"])
    return matched, result.passed


def exercise(origin, fixed):
    """Seven test passes, only five distinct tests. Which job repeated another suite?"""
    jobs = plan()
    report(origin, "ci-shards", "planned", [job["event"] for job in jobs])

    def check_in(step, event):
        report(origin, "ci-shards", step, [event])

    evidence = {}
    for job in jobs:
        name = job["name"]
        selection = "Catalog" if name == "Exports" and not fixed else name
        _, passed = run_job(job, selection, check_in)
        evidence[name] = (job["event"], f"planned {len(job['tests'])} {name} · passed {len(passed)} {selection}")
    return evidence
