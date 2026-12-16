"""Compare a course search upgrade by probe UUID, even when pass counts tie."""

import argparse
from contextlib import ExitStack
from http.client import HTTPException
import json
from pathlib import Path
import re
import signal
import sys
from tempfile import TemporaryDirectory
import time
import uuid

from course_search import capture

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "ui/checks"))
from live import LOCAL, get, listener, sample, terminate
from report import report
from simulate import DEFAULT_BINARY, report_lines


CONFIG = json.loads((HERE / "config.json").read_text())
PIPELINES = CONFIG["pipelines"]
WINDOW = PIPELINES[0]["max_seconds_to_reach_end"]
LIMIT = PIPELINES[0]["max_tracked_events"]
SIDES = ("current", "candidate")
STEPS = ("planned", "answered", "expected-present", "no-extras")


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field or probe name")
    return result


def validate(snapshot):
    if not isinstance(snapshot, dict) or set(snapshot) != {"expected", *SIDES}:
        raise ValueError("Provide expected, current and candidate objects")
    expected = snapshot["expected"]
    if not isinstance(expected, dict) or not 1 <= len(expected) <= LIMIT:
        raise ValueError(f"Plan between 1 and {LIMIT} probes")
    for section, probes in snapshot.items():
        if not isinstance(probes, dict) or probes.keys() - expected.keys():
            raise ValueError(f"{section} must be an object keyed by planned probe names")
        for name, ids in probes.items():
            if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", name):
                raise ValueError("Use short probe names with letters, digits, dots, dashes or underscores")
            if not isinstance(ids, list) or any(not isinstance(i, str) or not i.strip() for i in ids):
                raise ValueError(f"{section}.{name} must be an array of nonempty string IDs")
            if section == "expected" and len(set(ids)) != len(ids):
                raise ValueError(f"Each expected ID must be unique in {name}")


def checks(wanted, received):
    if received is None:
        return (True, False, False, False)
    expected, actual = set(wanted), set(received)
    return (True, True, expected <= actual, actual <= expected and len(actual) == len(received))


def compare(snapshot):
    validate(snapshot)
    return {name: {side: checks(ids, snapshot[side].get(name)) for side in SIDES}
            for name, ids in snapshot["expected"].items()}


def classify(results):
    before, after = (all(results[side]) for side in SIDES)
    if before:
        return "still passes" if after else "regression"
    return "recovered" if after else "both failed"


def missing(flags):
    return [key for key, passed in zip(STEPS, flags) if not passed]


def mask(flags):
    return f"0b{sum(1 << i for i, seen in enumerate(flags) if seen):032b}"


def send(origin, probes, events):
    # Only these UUIDs and fixed pipeline/service names reach Nomarch.
    for side in SIDES:
        for bit, service in enumerate(STEPS):
            batch = [events[name] for name, pair in probes.items() if pair[side][bit]]
            if batch:
                report(origin, "search-" + side, service, batch)


def verify(log, probes, events):
    expected = []
    for name, pair in probes.items():
        for side, flags in pair.items():
            status = "completed" if all(flags) else "did not complete"
            line = f'event id {events[name]} {status} pipeline "search-{side}" : {mask(flags)}'
            if not all(flags):
                line += " missing " + json.dumps(missing(flags))
            expected.append(line)
    if sorted(report_lines(log)) != sorted(expected):
        raise RuntimeError("Expected one matching Nomarch report per probe on each version")


def verify_ui(address, probes, events):
    count = sum(not all(flags) for pair in probes.values() for flags in pair.values())
    state = sample(address, 2 * len(probes), losses=count)
    if (state["demo"] or state["log"]["count"] != count or state["log"].get("problem")
            or state["log"]["partial"] or state["gaps"]):
        raise RuntimeError("Expected complete live reports for both versions")
    for name, pair in probes.items():
        result = get(address, "/api/lookup", {"X-Nomarch-Event": events[name]})
        found = sorted((row["id"], row["pipeline"], row["mask"], row["completed"], row["missing"] or [])
                       for row in result["rows"])
        expected = sorted((events[name], "search-" + side, mask(flags), all(flags), missing(flags))
                          for side, flags in pair.items())
        if result["limited"] or found != expected:
            raise RuntimeError(f"Expected both versions in the lookup for {name}")


def summarize(probes, events):
    for name, pair in probes.items():
        print(f"{name}  {events[name]}  {classify(pair)}")
        for side in SIDES:
            absent = missing(pair[side])
            if absent:
                print(f"  {side} missing {', '.join(absent)}")
    totals = {side: sum(all(pair[side]) for pair in probes.values()) for side in SIDES}
    print(f"Passed  current {totals['current']}/{len(probes)}  candidate {totals['candidate']}/{len(probes)}")
    print(f"Verified {len(probes) * 2} Nomarch reports across {len(probes)} probe UUIDs.")
    return totals["candidate"] == len(probes)


def run(work, probes, keep_open):
    path = work / "config.json"
    path.write_text(json.dumps(CONFIG))
    log = work / "nomarch.log"
    events = {name: str(uuid.uuid4()) for name in probes}
    with ExitStack() as stack:
        tracker, target = stack.enter_context(listener([DEFAULT_BINARY], log))
        started = time.monotonic()
        origin = "http://" + target
        if keep_open:
            ui, address = stack.enter_context(listener([
                ROOT / "ui/nomarch-ui", "-listen", LOCAL, "-interval", "2s", "-nomarch", origin,
                "-config", path, "-reports", log, "-lookup",
            ], work / "ui.log"))
            sample(address, 0)
        time.sleep(max(0, started + WINDOW + 0.1 - time.monotonic()))
        send(origin, probes, events)
        if keep_open:
            verify_ui(address, probes, events)
        else:
            time.sleep(WINDOW + 1.5)  # Include the next expiry tick.
        if tracker.poll() is not None:
            raise RuntimeError("Nomarch exited during the replay")
        verify(log, probes, events)
        passed = summarize(probes, events)
        if keep_open:
            print(f"Open http://{address}/#reports")
            print("Press Ctrl+C to stop the tracker and dashboard.", flush=True)
            try:
                while tracker.poll() is None and ui.poll() is None:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                return passed
            raise RuntimeError("An example process stopped early")
        return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--fixed", action="store_true", help="preserve punctuation and rebuild the index")
    source.add_argument("--snapshot", type=Path, help="read saved results instead of running the course search")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--keep-open", action="store_true", help="inspect the verified reports in Nomarch UI")
    mode.add_argument("--gate", action="store_true", help="exit 1 if any candidate result fails the plan")
    args = parser.parse_args()
    if not DEFAULT_BINARY.is_file():
        parser.error("run make server from the repository root first")
    if args.keep_open and not (ROOT / "ui/nomarch-ui").is_file():
        parser.error("run make dashboard from the repository root first")
    try:
        if args.snapshot:
            snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
        else:
            snapshot = capture(args.fixed)
        probes = compare(snapshot)
        with TemporaryDirectory() as directory:
            passed = run(Path(directory).resolve(), probes, args.keep_open)
        if args.gate and not passed:
            parser.exit(1, "Candidate failed one or more planned probes.\n")
    except KeyboardInterrupt:
        parser.exit(130, "Stopped before verification finished.\n")
    except (OSError, ValueError, RuntimeError, HTTPException) as exc:
        parser.exit(2, f"Comparison failed: {exc}\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
