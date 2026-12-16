"""Compare explicit CronJob slots with a saved kubectl get jobs -o json snapshot."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys


ANNOTATION = "batch.kubernetes.io/cronjob-scheduled-timestamp"


def minute(value):
    """Normalize whole-minute timestamps including explicit numeric offsets."""
    if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:00(Z|[+-][0-9]{2}:[0-5][0-9])", value):
        raise ValueError("expected a scheduled minute such as 2026-06-08T08:15:00Z")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return stamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def required(data, field):
    value = data.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing or invalid {field}")
    return value


def job_items(snapshot):
    kind = snapshot.get("kind")
    expected = {"List": "v1", "JobList": "batch/v1"}
    if (kind not in expected or snapshot.get("apiVersion") != expected[kind]
            or not isinstance(snapshot.get("items"), list)):
        raise ValueError("provide a v1 List or batch/v1 JobList")
    meta = snapshot.get("metadata", {})
    remaining = meta.get("remainingItemCount", 0)
    if meta.get("continue", "") != "" or type(remaining) is not int or remaining != 0:
        raise ValueError("incomplete Job list, collect all pages first")
    for job in snapshot["items"]:
        # A typed JobList can omit type metadata on the individual Jobs.
        typed = kind == "JobList"
        if (job.get("kind", "Job" if typed else None) != "Job"
                or job.get("apiVersion", "batch/v1" if typed else None) != "batch/v1"):
            raise ValueError("expected batch/v1 Jobs")
        yield job


def completed(job):
    states = {}
    for condition in job.get("status", {}).get("conditions", []):
        name = required(condition, "type")
        status = required(condition, "status")
        if name in states or status not in ("True", "False", "Unknown"):
            raise ValueError("ambiguous Job conditions")
        states[name] = status
    if "Complete" in states and ("Failed" in states or "FailureTarget" in states):
        raise ValueError("conflicting Job conditions")
    return states.get("Complete") == "True"


def group(plan, snapshot):
    """Map each planned instant to its distinct Job UIDs and completion states."""
    namespace, name, owner = (required(plan, k) for k in ("namespace", "cronjob", "uid"))
    slots = plan.get("slots")
    if not isinstance(slots, list) or not slots:
        raise ValueError("provide a nonempty list of expected slots")
    groups = {minute(slot): {} for slot in slots}
    if len(groups) != len(slots):
        raise ValueError("duplicate scheduled minute in plan")
    seen = set()
    for job in job_items(snapshot):
        meta = job["metadata"]
        if required(meta, "namespace") != namespace:
            continue
        owners = [ref for ref in meta.get("ownerReferences", []) if ref.get("controller") is True]
        if len(owners) > 1:
            raise ValueError("ambiguous Job controller")
        if not owners:
            continue
        ref = owners[0]
        if (ref.get("kind"), ref.get("apiVersion"), ref.get("name"), ref.get("uid")) != (
                "CronJob", "batch/v1", name, owner):
            continue
        at = minute(required(meta.get("annotations", {}), ANNOTATION))
        uid = required(meta, "uid")
        if uid in seen:
            raise ValueError("duplicate Job UID in snapshot")
        seen.add(uid)
        if at in groups:
            groups[at][uid] = completed(job)
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("jobs", help="saved JSON file or - for stdin")
    parser.add_argument("--strict", action="store_true",
                        help="exit 1 unless every slot has exactly one Job and it is Complete")
    args = parser.parse_args()
    try:
        source = sys.stdin.read() if args.jobs == "-" else Path(args.jobs).read_text(encoding="utf-8")
        groups = group(json.loads(args.plan.read_text(encoding="utf-8")), json.loads(source))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        parser.error(f"cannot compare snapshot ({error})")

    print("Scheduled UTC         Jobs  Complete")
    for at, jobs in sorted(groups.items()):
        print(f"{at}  {len(jobs):4d}  {sum(jobs.values()):8d}")
    total = sum(map(len, groups.values()))
    print(f"{total} Jobs match {sum(bool(j) for j in groups.values())} of {len(groups)} planned slots.")
    if args.strict and any(len(jobs) != 1 or not all(jobs.values()) for jobs in groups.values()):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
