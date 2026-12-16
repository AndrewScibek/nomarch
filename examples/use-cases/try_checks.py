"""Replay one attempt with skipped or repeated check-ins on a fresh loopback server."""

import argparse
import json
from pathlib import Path
import re
import signal
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit
import uuid

from capacity import wait_for
from report import report
from simulate import DEFAULT_BINARY, HERE, WINDOW, report_lines, running_server, terminate


def select(config, name):
    if not isinstance(config.get("version"), str):
        raise ValueError("provide a string version")
    pipelines = config.get("pipelines")
    if not isinstance(pipelines, list) or not pipelines:
        raise ValueError("provide at least one pipeline")
    choices = [p for p in pipelines if name is None or p.get("name") == name]
    if len(choices) != 1:
        raise ValueError("select exactly one pipeline with --pipeline")
    pipeline = choices[0]
    services = pipeline["services"]
    if not isinstance(services, list) or not 1 <= len(services) <= 32:
        raise ValueError("use 1 to 32 services")
    names = [s["name"] for s in services]
    for label in [pipeline["name"], *names]:
        if not isinstance(label, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", label):
            raise ValueError("this replay uses simple names such as schema-ready")
    if len(set(names)) != len(names) or not all(type(s["required"]) is bool for s in services):
        raise ValueError("give each service a unique name and a boolean required flag")
    window = pipeline["max_seconds_to_reach_end"]
    if type(window) is not int or not 1 <= window < 2**64:
        raise ValueError("use a positive integer deadline")
    if type(pipeline.get("log_completions", True)) is not bool:
        raise ValueError("log_completions must be a boolean")
    return pipeline


def plan(services, skip, repeat):
    names = {s["name"] for s in services}
    if (skip | repeat) - names:
        raise ValueError("unknown service in --skip or --repeat")
    if skip & repeat:
        raise ValueError("a service cannot be both skipped and repeated")
    sends = []
    # The report freezes at the first moment all required services have checked in.
    # Even an all-optional pipeline needs one observation to start tracking.
    missing = [s["name"] for s in services if s["required"] and s["name"] in skip]
    required = {s["name"] for s in services if s["required"]}
    mask = 0
    for index, service in enumerate(services):
        name = service["name"]
        if name in skip:
            continue
        if not sends or required:
            mask |= 1 << index
        required.discard(name)
        sends.extend([name] * (2 if name in repeat else 1))
    return sends, mask, missing


def run(binary, directory, pipeline, skip, repeat):
    name = pipeline["name"]
    sends, mask, missing = plan(pipeline["services"], skip, repeat)
    local = dict(pipeline, max_seconds_to_reach_end=WINDOW, log_completions=True)
    config = {"version": "try-checks-v1", "pipelines": [local]}
    event = str(uuid.uuid4())
    with running_server(binary, config, directory) as (_, url, log):
        print(f"Replaying {name} on {url} with a {WINDOW}s window and completion logs on.", flush=True)
        time.sleep(WINDOW + 0.1)
        for service in sends:
            report(url, name, service, [event])
        # Expiry confirms that repeats and late optional check-ins produced no second report.
        observed = int(bool(sends))
        wait_for(urlsplit(url).port, {name: {
            "events_added_total": observed,
            "events_updated_total": len(sends) - observed,
            "events_expired_total": observed,
            "events_suppressed_total": 0,
            "events_incomplete_total": int(bool(sends and missing)),
            "events_completed_total": int(bool(sends and not missing)),
        }})

    expected = []
    if sends:
        result = "did not complete" if missing else "completed"
        suffix = f" missing {json.dumps(missing)}" if missing else ""
        expected.append(f'event id {event} {result} pipeline "{name}" : {mask:#034b}{suffix}')
    actual = report_lines(log)
    if actual != expected:
        raise RuntimeError(f"Expected {expected}\nReceived {actual}")
    print(f"Check-ins: {len(sends)}   Distinct services: {len(set(sends))}   Reports: {len(actual)}")
    print(actual[0] if actual else "No report. No check-in started the timer.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, nargs="?", default=HERE / "config.json",
                        help="default is the eight application examples")
    parser.add_argument("--pipeline", help="required for a file with several pipelines")
    parser.add_argument("--skip", nargs="+", action="extend", default=[], metavar="SERVICE",
                        help="omit these check-ins")
    parser.add_argument("--repeat", nargs="+", action="extend", default=[], metavar="SERVICE",
                        help="send these twice")
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    args = parser.parse_args()
    if not args.binary.is_file():
        parser.error("run cargo build --release --locked or pass --binary")
    try:
        pipeline = select(json.loads(args.config.read_text(encoding="utf-8")), args.pipeline)
        with TemporaryDirectory() as directory:
            run(args.binary.resolve(), Path(directory), pipeline, set(args.skip), set(args.repeat))
    except (OSError, ValueError, KeyError, AttributeError, TypeError, RuntimeError) as error:
        parser.exit(1, f"Cannot replay check-ins: {error}\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
