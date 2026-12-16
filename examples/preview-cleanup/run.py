"""Replay six preview closures in two pipelines without calling GitHub or Kubernetes."""

import argparse
from http.client import HTTPException
from pathlib import Path
import signal
import sys

from audit import audit, load

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "use-cases"))
from paired import replay, terminate


def observations(jobs, findings):
    cases = {}
    for name, result in findings.items():
        job = {"close-seen"}
        if jobs.get(name) == "success":
            job.add("job-succeeded")
        state = {"close-seen"}
        if result.observed:
            state.add("observed")
        if result.old_gone:
            state.add("old-uid-gone")
        if result.as_planned:
            state.add("name-as-planned")
        cases[name] = {"preview-workflow": job, "preview-state": state}
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep-open", action="store_true", help="inspect both reports for each closure")
    args = parser.parse_args()
    try:
        config = load(HERE / "config.json")
        jobs = load(HERE / "jobs.json")
        findings = audit(load(HERE / "plan.json"), load(HERE / "responses.json"))
        cases = observations(jobs, findings)
        with replay(config, cases, args.keep_open) as events:
            for name, result in findings.items():
                print(f"{name}  {events[name]}  {jobs[name]:9}  {result.status:8}  {result.detail}")
            for pipe in config["pipelines"]:
                key = pipe["name"]
                required = {step["name"] for step in pipe["services"]}
                complete = sum(pair[key] == required for pair in cases.values())
                print(f"{key}  {complete}/{len(events)} completed")
            print(f"Verified {len(events) * 2} Nomarch reports across {len(events)} closure UUIDs.")
    except KeyboardInterrupt:
        parser.exit(130, "Stopped before verification finished.\n")
    except (OSError, ValueError, RuntimeError, HTTPException) as exc:
        parser.exit(2, f"Replay failed: {exc}\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
