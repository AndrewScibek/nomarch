"""Look up four release attempts on a temporary Nomarch server and dashboard."""

import argparse
import json
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
import time

from live import get, listener, LOCAL, ROOT, sample, terminate, WINDOW


def verify(address, attempts, expected):
    state = sample(address, 9, losses=3)
    log = state["log"]
    if (state["demo"] or state["gaps"] or not log.get("lookup") or log.get("problem")
            or log["count"] != 3 or log["partial"]):
        raise RuntimeError("Expected three live reports and UUID lookup in the primary log")
    counts = {
        "github-checks": (4, 7, 3),
        "release-candidate": (3, 8, 2),
        "k8s-rollout": (2, 3, 1),
    }
    if set(counts) != {row["name"] for row in state["pipelines"]}:
        raise RuntimeError("Expected the three release stages")
    for row in state["pipelines"]:
        added, updated, completed = counts[row["name"]]
        for name, value in dict(added=added, updated=updated, completed=completed, incomplete=1,
                                expired=added, tracked=0, suppressed=0).items():
            if row[name] != value:
                raise RuntimeError(f"Expected {name}={value} for {row['name']}, saw {row[name]}")

    observed = []
    losses = get(address, "/api/reports")
    for number, event in enumerate(attempts, 1):
        result = get(address, "/api/lookup", {"X-Nomarch-Event": event})
        if result["limited"] or len(result["rows"]) != min(number, 3):
            raise RuntimeError(f"Unexpected report count for attempt {number}")
        missing = []
        for row in result["rows"]:
            if row["id"] != event or row["completed"] == bool(row["missing"]):
                raise RuntimeError(f"Unexpected UUID or status for attempt {number}")
            verb = "completed" if row["completed"] else "did not complete"
            line = f'event id {event} {verb} pipeline "{row["pipeline"]}" : {row["mask"]}'
            if row["missing"]:
                line += f' missing {json.dumps(row["missing"])}'
                missing.extend(row["missing"])
            observed.append(line)
        outcome = "missing " + ", ".join(missing) if missing else "all three stages completed"
        print(f"Attempt {number} · {event} · {outcome}")

    if sorted(observed) != sorted(expected):
        raise RuntimeError(f"Expected {expected}\nReceived {observed}")
    if (len(losses) != 3 or {loss["id"] for loss in losses} != set(attempts[:3])
            or losses != get(address, "/api/reports")):
        raise RuntimeError("Expected an unchanged loss list with one report per incomplete attempt")
    print("Verified 27 check-ins, 6 completions and 3 losses across 4 UUIDs.")


def run(work, server, ui, examples, keep_open):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(examples))
    from release_path import configuration, exercise, expected_reports

    path = work / "config.json"
    path.write_text(json.dumps(configuration()))
    log = work / "nomarch.log"
    with listener([server], log) as (tracker, target):
        started = time.monotonic()
        origin = "http://" + target
        command = [ui, "-listen", LOCAL, "-interval", "2s", "-nomarch", origin,
                   "-config", path, "-reports", log, "-lookup"]
        with listener(command, work / "ui.log") as (dashboard, address):
            sample(address, 0)
            time.sleep(max(0, started + WINDOW + 0.1 - time.monotonic()))
            attempts = exercise(origin)
            verify(address, attempts, expected_reports(attempts))
            if keep_open:
                print(f"Open http://{address}/#reports?pipeline=k8s-rollout")
                print("Press Ctrl+C to stop both processes and remove the example files.", flush=True)
                try:
                    while tracker.poll() is None and dashboard.poll() is None:
                        time.sleep(0.5)
                except KeyboardInterrupt:
                    return
                raise RuntimeError("An example process exited early")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nomarch", type=Path, default=ROOT.parent / "nomarch",
                        help="path to the Nomarch server checkout")
    parser.add_argument("--examples", type=Path, default=ROOT.parent / "nomarch-examples",
                        help="path to the private nomarch-examples checkout")
    parser.add_argument("--keep-open", action="store_true", help="inspect the verified dashboard until Ctrl+C")
    args = parser.parse_args()
    source = args.nomarch.resolve()
    server, ui = source / "target/release/nomarch", ROOT / "nomarch-ui"
    examples = args.examples.resolve() / "examples/use-cases"
    for path in (server, ui, examples / "release_path.py", examples / "config.json"):
        if not path.is_file():
            parser.error(f"missing {path}, follow the steps in docs/walkthrough.md")
    try:
        with TemporaryDirectory() as work:
            run(Path(work), server, ui, examples, args.keep_open)
    except KeyboardInterrupt:
        parser.exit(130, "Stopped before verification finished.\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
