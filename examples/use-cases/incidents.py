"""Reproduce missed work on loopback. Run again with --fixed to verify the repair."""

import argparse
import json
from pathlib import Path
import signal
import tempfile
import time
from typing import NamedTuple
import uuid

import ci_shards
import config_reload
import meeting_moved
import podcast_mix
import repeated_hour
import split_shipment
from simulate import DEFAULT_BINARY, HERE, WINDOW, report_lines, running_server, terminate


# Expectations stay separate from the workers that decide when to check in.
# A repaired run must complete every item, including each healthy control.
CASES = {
    "meeting-moved": (meeting_moved.exercise, {
        "Design": ("old-cancelled",), "Launch": ("new-scheduled",), "Rehearsal": (),
    }),
    "split-shipment": (split_shipment.exercise, {
        "Turntable": (), "Speakers": ("carrier-scan",),
    }),
    "ci-shards": (ci_shards.exercise, {
        "Catalog": (), "Exports": ("plan-matched",), "Backup": (),
    }),
    "config-reload": (config_reload.exercise, {
        "poster-a": (), "poster-b": ("file-current", "process-current"), "poster-c": ("process-current",),
    }),
    "repeated-hour": (repeated_hour.exercise, {
        "01:00 -04:00": ("visible",), "01:00 -05:00": (), "02:00 -05:00": (),
    }),
    "podcast-mix": (podcast_mix.exercise, {
        "Theme": (), "Guest": ("mono-signal",),
    }),
}


class Result(NamedTuple):
    pipeline: str
    label: str
    event: str
    evidence: str
    mask: str
    missing: tuple

    def outcome(self):
        verb = "did not complete" if self.missing else "completed"
        line = f'{verb} pipeline "{self.pipeline}" : {self.mask}'
        return line + (f" missing {json.dumps(self.missing)}" if self.missing else "")

    def line(self):
        return f"event id {self.event} {self.outcome()}"


def configuration(names):
    unknown = set(names) - CASES.keys()
    if unknown:
        raise ValueError("unknown incident(s) " + ", ".join(sorted(unknown)))
    config = json.loads((HERE / "incidents.json").read_text())
    pipelines = config["pipelines"]
    if len(pipelines) != len(CASES) or {p["name"] for p in pipelines} != CASES.keys():
        raise ValueError("incidents.json and the runnable examples disagree")
    config["pipelines"] = [p for p in pipelines if not names or p["name"] in names]
    for pipeline in config["pipelines"]:
        pipeline["max_seconds_to_reach_end"] = WINDOW
    return config


def exercise(origin, config, fixed):
    results = []
    for pipeline in config["pipelines"]:
        name = pipeline["name"]
        services = [s["name"] for s in pipeline["services"]]
        play, expected = CASES[name]
        items = play(origin, fixed)
        if items.keys() != expected.keys():
            raise RuntimeError(f"{name} expected {list(expected)}, got {list(items)}")
        for label, (event, evidence) in items.items():
            missing = () if fixed else expected[label]
            if set(missing) - set(services):
                raise RuntimeError(f"Unknown service for {name} {label}")
            mask = sum(1 << i for i, service in enumerate(services) if service not in missing)
            results.append(Result(name, label, event, evidence, f"{mask:#034b}", missing))
    if len({uuid.UUID(r.event) for r in results}) != len(results):
        raise RuntimeError("Each item needs its own UUID")
    return results


def verify(log, results):
    actual = sorted(report_lines(log))
    expected = sorted(r.line() for r in results)
    if actual != expected:
        raise RuntimeError(f"Expected {expected}\nReceived {actual}")
    for result in results:
        print(f"{result.pipeline} · {result.label} · {result.event}")
        print("  " + result.evidence)
        print("  " + result.outcome())
    losses = sum(bool(r.missing) for r in results)
    print(f"Verified {len(results)} UUIDs. Completed {len(results) - losses}. Incomplete {losses}.")


def run(binary, config, directory, fixed):
    with running_server(binary, config, directory) as (_, origin, log):
        time.sleep(WINDOW + 0.1)  # Let startup suppression end before sending the first ID.
        results = exercise(origin, config, fixed)
        time.sleep(WINDOW + 1.5)  # Include the next expiry tick.
    verify(log, results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    parser.add_argument("--list", action="store_true", help="show available incidents and exit")
    parser.add_argument("--fixed", action="store_true", help="run the repaired applications on fresh IDs")
    parser.add_argument("pipelines", nargs="*", help="Default is all of " + ", ".join(CASES))
    args = parser.parse_args()
    if args.list:
        for name, (play, _) in CASES.items():
            print(f"{name:20} {play.__doc__}")
        return
    try:
        config = configuration(args.pipelines)
    except ValueError as error:
        parser.error(str(error))
    binary = args.binary.resolve()
    if not binary.is_file():
        parser.error("build the server with 'cargo build --release --locked' or pass --binary")
    try:
        with tempfile.TemporaryDirectory() as work:
            run(binary, config, Path(work), args.fixed)
    except KeyboardInterrupt:
        parser.exit(130, "Stopped before verification finished.\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
