"""Replay two related checks per case with one new UUID per pair."""

from contextlib import contextmanager, ExitStack
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import uuid

from report import report
from simulate import DEFAULT_BINARY, report_lines

ROOT = Path(__file__).resolve().parents[2]
DASHBOARD = ROOT / "ui/nomarch-ui"
sys.path.insert(0, str(ROOT / "ui/checks"))
from live import LOCAL, get, listener, sample, terminate


def layout(config, cases):
    """These small examples use only required steps and complete report logs."""
    order = {}
    for pipe in config["pipelines"]:
        if (not all(step["required"] for step in pipe["services"])
                or not pipe.get("log_completions", True)
                or len(cases) > pipe["max_tracked_events"]):
            raise ValueError("Use required steps, completion logs and capacity for every case")
        order[pipe["name"]] = [step["name"] for step in pipe["services"]]
    if not cases or len(order) != 2:
        raise ValueError("Replay at least one case across two pipelines")
    for pair in cases.values():
        if pair.keys() != order.keys():
            raise ValueError("Each case must identify both pipelines")
        for pipeline, seen in pair.items():
            if not seen or not seen.issubset(order[pipeline]):
                raise ValueError("Provide at least one configured step per pipeline")
    return order


def send(origin, order, cases, events):
    # Each POST carries only the names in the config and the UUIDs seen at this step.
    for pipeline, steps in order.items():
        for step in steps:
            batch = [events[name] for name, pair in cases.items() if step in pair[pipeline]]
            if batch:
                report(origin, pipeline, step, batch)


def expected_rows(order, cases, events):
    for name, pair in cases.items():
        for pipeline, seen in pair.items():
            steps = order[pipeline]
            bits = sum(1 << i for i, step in enumerate(steps) if step in seen)
            missing = [step for step in steps if step not in seen]
            yield events[name], pipeline, f"0b{bits:032b}", not missing, missing


def log_line(event, pipeline, mask, completed, missing):
    status = "completed" if completed else "did not complete"
    line = f'event id {event} {status} pipeline "{pipeline}" : {mask}'
    return line if completed else line + " missing " + json.dumps(missing)


def verify_ui(address, expected):
    count = sum(not row[3] for row in expected)
    state = sample(address, len(expected), losses=count)
    if (state["demo"] or state["log"]["count"] != count or state["log"].get("problem")
            or state["log"]["partial"] or state["gaps"]):
        raise RuntimeError("Expected complete live reports for both pipelines")
    found = []
    for event in dict.fromkeys(row[0] for row in expected):
        result = get(address, "/api/lookup", {"X-Nomarch-Event": event})
        if result["limited"] or len(result["rows"]) != 2:
            raise RuntimeError(f"Expected both pipelines in the lookup for {event}")
        for row in result["rows"]:
            if row["id"] != event:
                raise RuntimeError(f"Lookup returned a different UUID for {event}")
            found.append((event, row["pipeline"], row["mask"], row["completed"], row["missing"] or []))
    if sorted(found) != sorted(expected):
        raise RuntimeError("UUID lookups did not match the expected reports")


@contextmanager
def replay(config, cases, keep_open):
    order = layout(config, cases)
    if not DEFAULT_BINARY.is_file():
        raise ValueError("run make server from the repository root first")
    if keep_open and not DASHBOARD.is_file():
        raise ValueError("run make dashboard from the repository root first")
    window = max(p["max_seconds_to_reach_end"] for p in config["pipelines"])
    events = {name: str(uuid.uuid4()) for name in cases}
    expected = list(expected_rows(order, cases, events))
    with TemporaryDirectory() as directory, ExitStack() as stack:
        work = Path(directory).resolve()
        path = work / "config.json"
        path.write_text(json.dumps(config))
        log = work / "nomarch.log"
        tracker, target = stack.enter_context(listener([DEFAULT_BINARY], log))
        started = time.monotonic()
        origin = "http://" + target
        if keep_open:
            ui, address = stack.enter_context(listener([
                DASHBOARD, "-listen", LOCAL, "-interval", "2s", "-nomarch", origin,
                "-config", path, "-reports", log, "-lookup",
            ], work / "ui.log"))
            sample(address, 0)
        time.sleep(max(0, started + window + 0.1 - time.monotonic()))
        send(origin, order, cases, events)
        if keep_open:
            verify_ui(address, expected)
        else:
            time.sleep(window + 1.5)  # Include the next expiry tick.
        if tracker.poll() is not None:
            raise RuntimeError("Nomarch exited during the replay")
        if sorted(report_lines(log)) != sorted(log_line(*row) for row in expected):
            raise RuntimeError("Expected one matching Nomarch report per case on each pipeline")
        yield events
        if keep_open:
            print(f"Open http://{address}/#reports")
            print("Press Ctrl+C to stop the tracker and dashboard.", flush=True)
            try:
                while tracker.poll() is None and ui.poll() is None:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                return
            raise RuntimeError("An example process stopped early")
