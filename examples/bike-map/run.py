"""Replay four successful Kubernetes Jobs against four expected bike-map updates."""

import argparse
import json
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
import time
import uuid

from audit import group, minute

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "use-cases"))
from loopback import download_server, fetch
from report import report
from simulate import DEFAULT_BINARY, WINDOW, report_lines, running_server, terminate


def read(name):
    return json.loads((HERE / name).read_text())


def fresh(data, uid, at):
    """The same completed Job must have a count from this station and slot."""
    try:
        item = json.loads(data)
        return (item["job"] == uid and item["station"] == "Pier"
                and minute(item["observed"]) == at
                and type(item["bikes"]) is int and item["bikes"] >= 0)
    except (TypeError, ValueError, KeyError, OverflowError):
        return False


def observe(url, groups, port):
    # A production observer would send "due" at each scheduled minute.
    # This compressed replay starts all four timers together.
    slots = {at: str(uuid.uuid4()) for at in sorted(groups)}
    jobs = {uid: str(uuid.uuid4()) for group_jobs in groups.values() for uid in group_jobs}
    samples = {}
    report(url, "bike-slot", "due", list(slots.values()))
    for at, matches in sorted(groups.items()):
        for uid, complete in matches.items():
            report(url, "bike-job", "created", [jobs[uid]])
            report(url, "bike-slot", "job-seen", [slots[at]])
            if not complete:
                continue
            report(url, "bike-job", "job-complete", [jobs[uid]])
            data = fetch(port, "/maps/" + uid)
            samples[uid] = data
            if fresh(data, uid, at):
                report(url, "bike-slot", "fresh-map", [slots[at]])
    return slots, jobs, samples


def verify_samples(groups, names, samples):
    # A slot-level success alone cannot tell us which duplicate wrote the fresh map.
    expected = {
        "bike-map-1": ("08:00", "08:00", 6),
        "bike-map-2": ("08:30", "08:00", 6),
        "bike-map-3": ("08:30", "08:30", 3),
        "bike-map-4": ("08:45", "08:30", 3),
    }
    for at, matches in groups.items():
        for uid in matches:
            slot, observed, count = expected.pop(names[uid])
            stamp = f"2026-06-08T{observed}:00Z"
            data = samples.get(uid)
            if (at != f"2026-06-08T{slot}:00Z" or not fresh(data, uid, stamp)
                    or json.loads(data)["bikes"] != count):
                raise RuntimeError(f"Unexpected map sample for {names[uid]}")
    if expected:
        raise RuntimeError(f"Missing map samples for {sorted(expected)}")


def verify(log, slots, jobs):
    expected = []
    for event in jobs.values():
        expected.append(f'event id {event} completed pipeline "bike-job" : {3:#034b}')
    results = {
        "08:00": (7, []),
        "08:15": (1, ["job-seen", "fresh-map"]),
        "08:30": (7, []),
        "08:45": (3, ["fresh-map"]),
    }
    for at, event in slots.items():
        mask, missing = results[at[11:16]]
        status = "did not complete" if missing else "completed"
        suffix = f" missing {json.dumps(missing)}" if missing else ""
        expected.append(f'event id {event} {status} pipeline "bike-slot" : {mask:#034b}{suffix}')
    actual = report_lines(log)
    if (len(slots) != 4 or len(jobs) != 4 or len(set(jobs.values()) | set(slots.values())) != 8
            or sorted(actual) != sorted(expected)):
        raise RuntimeError(f"Unexpected reports\nExpected {expected}\nReceived {actual}")
    return actual


def run(binary, directory):
    config = read("config.json")
    for pipeline in config["pipelines"]:
        pipeline["max_seconds_to_reach_end"] = WINDOW
    snapshot = read("jobs.json")
    groups = group(read("plan.json"), snapshot)
    names = {job["metadata"]["uid"]: job["metadata"]["name"] for job in snapshot["items"]}
    artifacts = read("maps.json")
    maps = {item["job"]: json.dumps(item).encode() for item in artifacts}
    if len(maps) != len(artifacts) or maps.keys() != names.keys():
        raise ValueError("expected one map artifact per Job")
    routes = {"/maps/" + key: key for key in maps}
    with running_server(binary, config, directory) as (_, url, log):
        print(f"Waiting {WINDOW}s for startup suppression to end on {url}...", flush=True)
        time.sleep(WINDOW + 0.1)
        with download_server(maps, routes, "application/json") as port:
            slots, jobs, samples = observe(url, groups, port)
            verify_samples(groups, names, samples)
        time.sleep(WINDOW + 1.5)
    lines = verify(log, slots, jobs)
    print("Scheduled UTC         Jobs  Slot UUID")
    for at, event in slots.items():
        print(f"{at}  {len(groups[at]):4d}  {event}")
        for uid in groups[at]:
            item = json.loads(samples[uid])
            label = "current" if fresh(samples[uid], uid, at) else "stale"
            print(f'  {names[uid]}  {item["bikes"]} bikes at {item["observed"][11:16]}'
                  f'  {label}  {jobs[uid]}')
    for line in lines:
        print(line)
    print("Verified 4 completed Jobs. Only 2 of 4 scheduled updates have a fresh map.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    args = parser.parse_args()
    if not args.binary.is_file():
        parser.error("build Nomarch with cargo build --release --locked or pass --binary")
    with TemporaryDirectory() as directory:
        run(args.binary.resolve(), Path(directory))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
