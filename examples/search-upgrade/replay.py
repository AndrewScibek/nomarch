"""Compare a course search upgrade by probe UUID, even when pass counts tie."""

import argparse
from http.client import HTTPException
import json
from pathlib import Path
import re
import signal
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "use-cases"))
from course_search import capture
from paired import replay, terminate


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


def observations(probes):
    return {name: {"search-" + side: {step for step, ok in zip(STEPS, flags) if ok}
                   for side, flags in pair.items()}
            for name, pair in probes.items()}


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--fixed", action="store_true", help="preserve punctuation and rebuild the index")
    source.add_argument("--snapshot", type=Path, help="read saved results instead of running the course search")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--keep-open", action="store_true", help="inspect the verified reports in Nomarch UI")
    mode.add_argument("--gate", action="store_true", help="exit 1 if any candidate result fails the plan")
    args = parser.parse_args()
    try:
        if args.snapshot:
            snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
        else:
            snapshot = capture(args.fixed)
        probes = compare(snapshot)
        with replay(CONFIG, observations(probes), args.keep_open) as events:
            passed = summarize(probes, events)
        if args.gate and not passed:
            parser.exit(1, "Candidate failed one or more planned probes.\n")
    except KeyboardInterrupt:
        parser.exit(130, "Stopped before verification finished.\n")
    except (OSError, ValueError, RuntimeError, HTTPException) as exc:
        parser.exit(2, f"Comparison failed: {exc}\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
