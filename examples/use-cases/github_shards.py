"""Manual GitHub Actions template for matching each test job to its plan."""

import argparse
import http.client
import json
import os
from pathlib import Path

from ci_shards import plan, run_job
from report import report


def notify(step, *events):
    # A monitoring outage must not change the test result.
    try:
        report(os.environ.get("NOMARCH_URL", ""), "ci-shards", step, events)
    except (ValueError, OSError, RuntimeError, http.client.HTTPException):
        print(f"::warning::Nomarch did not confirm {step}. Check the reporting path.")


def write_plan(run, attempt):
    jobs = plan()
    include = []
    for job in jobs:
        item = dict(job, run=run, attempt=attempt)
        include.append({"name": job["name"], "plan": json.dumps(item, separators=(",", ":"))})
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        print("matrix=" + json.dumps({"include": include}, separators=(",", ":")), file=output)
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as summary:
        print(f"### Nomarch · run {run}, attempt {attempt}\n", file=summary)
        print("| Job | Expected tests | UUID |\n| --- | ---: | --- |", file=summary)
        for job in jobs:
            print(f"| {job['name']} | {len(job['tests'])} | `{job['event']}` |", file=summary)
    notify("planned", *(job["event"] for job in jobs))


def check_job(run, attempt):
    job = json.loads(os.environ["SHARD_PLAN"])
    current = (job["run"], job["attempt"]) == (run, attempt)
    if not current:
        print("::warning::This plan belongs to a different attempt. Running tests without check-ins.")
    name = job["name"]
    repeat = os.environ.get("REPEAT_CATALOG", "").lower() == "true"
    selection = "Catalog" if repeat and name == "Exports" else name
    matched, passed = run_job(job, selection, notify if current else lambda *_: None)
    print(f"{name} expected {len(job['tests'])} tests. {selection} passed {len(passed)}.")
    if not matched:
        print("Missing", sorted(set(job["tests"]) - set(passed)))
        print("Unexpected", sorted(set(passed) - set(job["tests"])))
        raise SystemExit("The successful tests do not match this job's plan.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("plan", "check"))
    args = parser.parse_args()
    task = write_plan if args.operation == "plan" else check_job
    task(os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"])


if __name__ == "__main__":
    main()
