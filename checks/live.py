"""Check the live dashboard with the server's examples on two disposable ports."""

import argparse
from contextlib import contextmanager
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlencode
import uuid


ROOT = Path(__file__).resolve().parents[1]
LOCAL = "127.0.0.1:0"
WINDOW = 2


@contextmanager
def listener(command, log):
    # Each process binds a free loopback port. Only direct children started
    # here are signalled, including when a test or the other process fails.
    with log.open("wb") as output:
        child = subprocess.Popen(command, cwd=log.parent, start_new_session=True,
                                 env=dict(os.environ, NOMARCH_BIND=LOCAL),
                                 stdout=output, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and child.poll() is None:
                match = re.search(r"listening on (?:http://)?(127\.0\.0\.1:\d+)", log.read_text())
                if match:
                    yield child, match[1]
                    return
                time.sleep(0.05)
            raise RuntimeError(f"{command[0]} did not start\n{log.read_text()[:1000]}")
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                    raise


def get(address, path, headers=None):
    # No proxy or redirects. The address comes from the UI we just started.
    conn = HTTPConnection(address, timeout=3)
    try:
        conn.request("GET", path, headers=headers or {})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"{path} returned HTTP {response.status}")
        return json.loads(response.read())
    finally:
        conn.close()


def exceed_limit(target, pipeline):
    # The temporary tracker has room for two UUIDs. The entire three-ID
    # batch must be rejected, leaving room for both regular examples.
    payload = json.dumps({
        "pipeline": pipeline["name"],
        "service": pipeline["services"][0]["name"],
        "events": [str(uuid.uuid4()) for _ in range(3)],
    })
    conn = HTTPConnection(target, timeout=3)
    try:
        conn.request("POST", "/events", payload, {"Content-Type": "application/json"})
        response = conn.getresponse()
        if (response.status != 503 or response.getheader("Retry-After") != "1"
                or json.loads(response.read()) != {"error": "pipeline event limit reached"}):
            raise RuntimeError("Expected the temporary server to reject a three-ID batch")
    finally:
        conn.close()


def sample(address, expired, losses=None):
    if losses is None:
        losses = expired // 2
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        state = get(address, "/api/state")
        if state["at"] and not state.get("problem") and state["lifetime"]["expired"] >= expired:
            # Metrics and the report file are sampled separately.
            if state["log"]["count"] >= losses:
                return state
        time.sleep(0.15)
    raise RuntimeError(f"Timed out waiting for {expired} expiries, saw {state['lifetime']} and {state['log']}")


def check(state, pipelines, reports, expected, show_limit):
    log = state["log"]
    if state["demo"] or state["gaps"] or not log["enabled"] or log.get("problem") or log["partial"]:
        raise RuntimeError("Expected uninterrupted live samples and a complete report file")
    rows = {row["name"]: row for row in state["pipelines"]}
    if set(rows) != {p["name"] for p in pipelines}:
        raise RuntimeError(f"Wrong pipelines: {sorted(rows)}")
    for pipeline in pipelines:
        row = rows[pipeline["name"]]
        counts = dict(added=2, updated=2 * len(pipeline["services"]) - 2, expired=2,
                      completed=1, incomplete=1, tracked=0, queued=0, suppressed=0,
                      limitRejected=int(show_limit), queueFull=0, unavailable=0)
        definition = row.get("definition", {})
        if definition.get("services") != pipeline["services"]:
            raise RuntimeError(f"Service order or flags differ for {row['name']}")
        for key in ("max_seconds_to_reach_end", "max_tracked_events"):
            if definition.get(key) != pipeline.get(key):
                raise RuntimeError(f"{key} differs for {row['name']}")
        for name, count in counts.items():
            if row[name] != count:
                raise RuntimeError(f"{row['name']} expected {name}={count}, saw {row[name]}")
    details = state.get("intake", [])
    if show_limit:
        if (len(details) != len(rows) or {row["pipeline"] for row in details} != set(rows)
                or sum(point["rejected"] for point in state["points"]) != len(rows)):
            raise RuntimeError("Expected one refused batch in the chart for every pipeline")
        period = state["barPeriod"]
        expected_by_time = {}
        for point in state["points"]:
            if point["rejected"]:
                through = min(state["at"], ((point["at"] + period - 1) // period) * period)
                expected_by_time[through] = expected_by_time.get(through, 0) + point["rejected"]
        for row in details:
            if row["limitRejected"] != 1 or row["queueFull"] or row["unavailable"]:
                raise RuntimeError(f"Wrong intake reason for {row['pipeline']}")
            expected_by_time[row["through"]] -= 1
        if any(expected_by_time.values()):
            raise RuntimeError("The intake details disagree with the chart")
    elif details:
        raise RuntimeError("Unexpected intake failures")
    actual = []
    for report in reports:
        if not state["at"] - state["range"] < report["at"] <= state["at"]:
            raise RuntimeError("Report outside the displayed time range")
        actual.append(f'event id {report["id"]} did not complete pipeline "{report["pipeline"]}" : '
                      f'{report["mask"]} missing {json.dumps(report["missing"])}')
    if sorted(actual) != sorted(expected):
        raise RuntimeError(f"Expected {expected}\nReceived {actual}")


def run(directory, args, config, exercise):
    path = directory / "config.json"
    path.write_text(json.dumps(config))
    log = directory / "nomarch.log"
    with listener([args.server], log) as (server, target):
        started = time.monotonic()
        dashboard = [args.ui, "-listen", LOCAL, "-nomarch", "http://" + target,
                     "-interval", "2s", "-config", path, "-reports", log]
        with listener(dashboard, directory / "ui.log") as (ui, address):
            sample(address, 0)  # Establish the baseline before any check-ins.
            time.sleep(max(0, started + WINDOW + 0.1 - time.monotonic()))
            expected = []
            for pipeline in config["pipelines"]:
                if server.poll() is not None:
                    raise RuntimeError("Nomarch stopped before all checks were sent")
                if args.show_limit:
                    exceed_limit(target, pipeline)
                _, loss = exercise("http://" + target, pipeline)
                expected.append(loss)
            state = sample(address, 2 * len(expected))
            reports = get(address, "/api/reports")
            check(state, config["pipelines"], reports, expected, args.show_limit)
            for report in sorted(reports, key=lambda r: r["pipeline"]):
                print(report["pipeline"], report["id"], "missing", ", ".join(report["missing"]))
            count = len(reports)
            plural = "" if count == 1 else "s"
            print(f"Verified {count} completion{plural} and {count} loss report{plural} in live mode.")
            if args.show_limit:
                print("Verified one rejected batch per pipeline. No rejected IDs entered the window.")
            if args.keep_open:
                params = "?" + urlencode({"pipeline": reports[0]["pipeline"]}) if count == 1 else ""
                print(f"Open http://{address}/#reports{params}")
                print("Press Ctrl+C to stop both processes and remove the example files.", flush=True)
                try:
                    while server.poll() is None and ui.poll() is None:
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
    parser.add_argument("--keep-open", action="store_true", help="leave the verified dashboard open until Ctrl+C")
    parser.add_argument("--show-limit", action="store_true",
                        help="also reject a three-ID batch in a two-ID window per pipeline")
    parser.add_argument("pipelines", nargs="*", help="example names, defaults to all eight")
    args = parser.parse_args()
    source = args.nomarch.resolve()
    examples = args.examples.resolve() / "examples/use-cases"
    args.server, args.ui = source / "target/release/nomarch", ROOT / "nomarch-ui"
    for path in (args.server, args.ui, examples / "simulate.py", examples / "config.json"):
        if not path.is_file():
            parser.error(f"missing {path}, follow the build steps in docs/walkthrough.md")
    config = json.loads((examples / "config.json").read_text())
    names = {p["name"] for p in config["pipelines"]}
    unknown = set(args.pipelines) - names
    if unknown:
        parser.error("unknown example(s) " + ", ".join(sorted(unknown)))
    if args.pipelines:
        config["pipelines"] = [p for p in config["pipelines"] if p["name"] in args.pipelines]
    for pipeline in config["pipelines"]:
        pipeline["max_seconds_to_reach_end"] = WINDOW
        if args.show_limit:
            pipeline["max_tracked_events"] = 2
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(examples))
    from simulate import exercise

    try:
        with TemporaryDirectory() as work:
            run(Path(work), args, config, exercise)
    except KeyboardInterrupt:
        parser.exit(130, "Stopped before verification finished.\n")


def terminate(signum, _frame):
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
