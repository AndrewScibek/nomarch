"""Check the live dashboard with the server's examples on two disposable ports."""

import argparse
from contextlib import closing, contextmanager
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
def listener(command, log, *, environment=None):
    # Each process binds a free loopback port. Only direct children started
    # here are signalled, including when a test or the other process fails.
    with log.open("wb") as output:
        env = os.environ if environment is None else environment
        child = subprocess.Popen(command, cwd=log.parent, start_new_session=True,
                                 env=dict(env, NOMARCH_BIND=LOCAL),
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


class DashboardError(RuntimeError):
    def __init__(self, path, status):
        super().__init__(f"{path} returned HTTP {status}")
        self.status = status


def get(address, path, headers=None):
    # No proxy or redirects. The address comes from the UI we just started.
    conn = HTTPConnection(address, timeout=3)
    try:
        conn.request("GET", path, headers=headers or {})
        response = conn.getresponse()
        if response.status != 200:
            raise DashboardError(path, response.status)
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


def applications(server, target, address, config, show_limit):
    from simulate import exercise

    expected = []
    for pipeline in config["pipelines"]:
        if server.poll() is not None:
            raise RuntimeError("Nomarch stopped before all checks were sent")
        if show_limit:
            exceed_limit(target, pipeline)
        _, loss = exercise("http://" + target, pipeline)
        expected.append(loss)
    state = sample(address, 2 * len(expected))
    reports = get(address, "/api/reports")
    check(state, config["pipelines"], reports, expected, show_limit)
    for report in sorted(reports, key=lambda r: r["pipeline"]):
        print(report["pipeline"], report["id"], "missing", ", ".join(report["missing"]))
    count = len(reports)
    plural = "" if count == 1 else "s"
    print(f"Verified {count} completion{plural} and {count} loss report{plural} in live mode.")
    if show_limit:
        print("Verified one rejected batch per pipeline. No rejected IDs entered the window.")
    params = "?" + urlencode({"pipeline": reports[0]["pipeline"]}) if count == 1 else ""
    return "#reports" + params


def check_batches(target, address, log):
    from batching import PIPELINE, send_example, verify

    attempts = [str(uuid.uuid4()) for _ in range(12)]
    with closing(HTTPConnection(target, timeout=5)) as conn:
        count = send_example(conn, attempts)
        state = sample(address, 12, losses=1)
        verify(conn, log, attempts, count, incomplete=True)
        # This server started with empty counters. Every observed timing
        # bucket should equal the corresponding cumulative Prometheus value.
        conn.request("GET", "/metrics")
        response = conn.getresponse()
        buckets = {}
        for line in response.read().decode().splitlines():
            if line.startswith("nomarch_batch_processing_seconds_bucket{"):
                limit = re.search(r'\ble="([^"]+)"', line)
                buckets[float(limit[1])] = int(line.split()[-1])
        if response.status != 200 or buckets.pop(float("inf"), None) != count or not buckets:
            raise RuntimeError("Expected one histogram covering every processed batch")
        times = dict(upperSeconds=sorted(buckets), atMost=[buckets[b] for b in sorted(buckets)])
        for params in ({"view": "summary"}, {"pipeline": PIPELINE}):
            view = get(address, "/api/state?timings=1&" + urlencode(params))
            if view.get("timings") != times or view["summary"]["batches"] != count:
                raise RuntimeError(f"Processing times differ from Nomarch for {params}")
    rows = state["pipelines"]
    if (state["demo"] or state["gaps"] or len(rows) != 1 or rows[0]["name"] != PIPELINE
            or state["summary"]["seconds"] <= 0 or count != 12):
        raise RuntimeError("Expected uninterrupted live samples and twelve processed batches")
    expected = dict(added=12, updated=24, batches=12, completed=11, incomplete=1,
                    expired=12, suppressed=0, queueFull=0, limitRejected=0, unavailable=0)
    for item in (rows[0], state["summary"], state["lifetime"]):
        for name, value in expected.items():
            if item[name] != value:
                raise RuntimeError(f"Expected {name}={value}, saw {item[name]}")
    bars = state.get("batchBars", [])
    if (sum(bar["checkins"] for bar in bars) != 36 or sum(bar["batches"] for bar in bars) != 12
            or any(bar["through"] > state["at"] for bar in bars)):
        raise RuntimeError("Expected chart columns to match the observed batches and check-ins")
    reports = get(address, "/api/reports")
    if (len(reports) != 1 or reports[0]["id"] != attempts[-1]
            or reports[0]["pipeline"] != PIPELINE or reports[0]["missing"] != ["effect-committed"]):
        raise RuntimeError("Expected only the last alert to miss its effect")
    print("Verified 36 check-ins in 12 batches, 3 per batch, 11 completions and 1 loss.")
    print(f"Verified all {len(buckets)} finite processing thresholds against /metrics.")
    return "#pipelines?table=batches"


def check_capacity(target, address, config):
    from capacity import ROLLOUT, SLOTS, fill

    pipelines = config["pipelines"]
    fill("http://" + target, pipelines)
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        state = get(address, "/api/state?view=summary")
        if (state["summary"]["completed"] == len(pipelines) * SLOTS
                and state["summary"]["limitRejected"] == 1):
            break
        time.sleep(0.15)
    else:
        raise RuntimeError("Timed out waiting for completions and the ID refusal")
    rows = {p["name"]: p for p in state["pipelines"]}
    if state["demo"] or state["gaps"] or state.get("problem") or set(rows) != {p["name"] for p in pipelines}:
        raise RuntimeError("Expected three live pipelines with uninterrupted samples")
    for pipeline in pipelines:
        name = pipeline["name"]
        row = rows[name]
        expected = dict(tracked=SLOTS, added=SLOTS, completed=SLOTS, expired=0, incomplete=0,
                        queued=0, queueFull=0, unavailable=0, limitRejected=int(name == ROLLOUT))
        for key, value in expected.items():
            if row[key] != value:
                raise RuntimeError(f"Unexpected {name} {key}={row[key]}, expected {value}")
        for gauge, key in (("trackingLimit", "max_tracked_events"), ("trackingWindow", "max_seconds_to_reach_end")):
            value = pipeline.get(key, 0)
            if row["definition"].get(key, 0) != value or row.get(gauge, value) != value:
                raise RuntimeError(f"{name} {key} differs from the exercise settings")
    print("Verified three windows, twelve tracked IDs, one refused batch and no queued work.")
    return "#pipelines?table=capacity"


def check_incidents(target, address, config, log, fixed):
    import incidents

    results = incidents.exercise("http://" + target, config, fixed)
    losses = [r for r in results if r.missing]
    state = sample(address, len(results), losses=len(losses))
    info = state["log"]
    if (state["demo"] or state["gaps"] or not info.get("lookup") or info.get("problem")
            or info["count"] != len(losses) or info["partial"]):
        raise RuntimeError("Expected uninterrupted samples and a complete incident log")
    incidents.verify(log, results)
    rows = {p["name"]: p for p in state["pipelines"]}
    if set(rows) != {r.pipeline for r in results}:
        raise RuntimeError("Wrong set of incident pipelines")
    for name, row in rows.items():
        total = sum(r.pipeline == name for r in results)
        missing = sum(r.pipeline == name for r in losses)
        counts = dict(added=total, expired=total, tracked=0, suppressed=0,
                      completed=total - missing, incomplete=missing)
        if any(row[key] != value for key, value in counts.items()):
            raise RuntimeError(f"Unexpected pipeline counters for {name}")
    reports = get(address, "/api/reports")
    observed = sorted((r["pipeline"], r["id"], r["mask"], tuple(r["missing"])) for r in reports)
    expected = sorted((r.pipeline, r.event, r.mask, r.missing) for r in losses)
    if observed != expected:
        raise RuntimeError(f"Expected {expected}\nReceived {observed}")
    for result in results:
        lookup = get(address, "/api/lookup", {"X-Nomarch-Event": result.event})
        if lookup["limited"] or len(lookup["rows"]) != 1:
            raise RuntimeError(f"Expected one match for {result.label}")
        row = lookup["rows"][0]
        if (row["pipeline"] != result.pipeline or row["id"] != result.event
                or row["mask"] != result.mask or tuple(row["missing"] or ()) != result.missing
                or row["completed"] != (not result.missing)):
            raise RuntimeError(f"Unexpected lookup for {result.label}")
    print("All UUID lookups and the loss list match Nomarch's log.")
    if len(config["pipelines"]) == 1:
        return "#reports?" + urlencode({"pipeline": results[0].pipeline})
    return "#reports"


def run(directory, args, config):
    path = directory / "config.json"
    path.write_text(json.dumps(config))
    log = directory / "nomarch.log"
    with listener([args.server], log) as (server, target):
        started = time.monotonic()
        dashboard = [args.ui, "-listen", LOCAL, "-nomarch", "http://" + target,
                     "-interval", "2s", "-config", path, "-reports", log]
        if args.incidents:
            dashboard.append("-lookup")
        with listener(dashboard, directory / "ui.log") as (ui, address):
            sample(address, 0)  # Establish the baseline before any check-ins.
            if args.capacity:
                fragment = check_capacity(target, address, config)
            else:
                # Only the scenarios with deliberate losses need to wait out warmup.
                time.sleep(max(0, started + WINDOW + 0.1 - time.monotonic()))
                if args.batches:
                    fragment = check_batches(target, address, log)
                elif args.incidents:
                    fragment = check_incidents(target, address, config, log, args.fixed)
                else:
                    fragment = applications(server, target, address, config, args.show_limit)
            if args.keep_open:
                print(f"Open http://{address}/{fragment}")
                print("Press Ctrl+C to stop both processes and remove the example files.", flush=True)
                try:
                    while server.poll() is None and ui.poll() is None:
                        time.sleep(0.5)
                except KeyboardInterrupt:
                    return
                raise RuntimeError("An example process exited early")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nomarch", type=Path, default=ROOT.parent,
                        help="repository root containing target/release/nomarch")
    parser.add_argument("--examples", type=Path, default=ROOT.parent,
                        help="repository root containing examples/use-cases")
    parser.add_argument("--keep-open", action="store_true", help="leave the verified dashboard open until Ctrl+C")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--capacity", action="store_true",
                      help="compare full, partly filled and uncapped windows")
    mode.add_argument("--batches", action="store_true",
                        help="verify the webhook batching example on its own")
    mode.add_argument("--incidents", action="store_true",
                      help="inspect application incidents with UUID lookup enabled")
    parser.add_argument("--fixed", action="store_true", help="replay --incidents after repairs")
    parser.add_argument("--show-limit", action="store_true",
                        help="also reject a three-ID batch in a two-ID window per pipeline")
    parser.add_argument("pipelines", nargs="*", help="example names, defaults to all in the selected set")
    args = parser.parse_args()
    if (args.batches or args.capacity) and (args.pipelines or args.show_limit):
        parser.error("omit pipeline names and --show-limit with --capacity or --batches")
    if args.fixed and not args.incidents:
        parser.error("--fixed requires --incidents")
    if args.incidents and args.show_limit:
        parser.error("omit --show-limit with --incidents")
    source = args.nomarch.resolve()
    examples = args.examples.resolve() / "examples/use-cases"
    args.server, args.ui = source / "target/release/nomarch", ROOT / "nomarch-ui"
    for path in (args.server, args.ui, examples / "simulate.py", examples / "config.json"):
        if not path.is_file():
            parser.error(f"missing {path}, follow the build steps in docs/walkthrough.md")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(examples))
    if args.capacity:
        try:
            import capacity
        except ModuleNotFoundError:
            parser.error("missing capacity.py under examples/use-cases")
        config = capacity.configuration(60)
    elif args.batches:
        try:
            import batching
        except ModuleNotFoundError:
            parser.error("missing batching.py under examples/use-cases")
        if not hasattr(batching, "send_example"):
            parser.error("the selected batching.py lacks send_example")
        config = batching.configuration(WINDOW)
    elif args.incidents:
        try:
            import incidents
            config = incidents.configuration(args.pipelines)
        except (ModuleNotFoundError, FileNotFoundError, ValueError) as error:
            parser.error(str(error))
    else:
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

    try:
        with TemporaryDirectory() as work:
            run(Path(work), args, config)
    except KeyboardInterrupt:
        parser.exit(130, "Stopped before verification finished.\n")


def terminate(signum, _frame):
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
