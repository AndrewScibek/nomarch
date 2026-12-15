"""Compare one split signup with an ordinary missing owner grant on loopback."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
import time

from live import get, listener, LOCAL, ROOT, sample, terminate, WINDOW


def check(address, split, primary_loss, other_loss):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        state = sample(address, 5)
        reports = get(address, "/api/reports")
        if state.get("comparison", {}).get("count") == 2 and len(reports) == 2:
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("Both readers should have two loss reports")
    if state["demo"] or state.get("problem") or state["gaps"]:
        raise RuntimeError("Expected continuous live samples")
    for field in ("log", "comparison"):
        info = state[field]
        if info["count"] != 2 or info["partial"] or info.get("problem"):
            raise RuntimeError(f"Unexpected {field} status {info}")
    for name, expected in dict(added=5, updated=15, completed=3, expired=5, incomplete=2).items():
        if state["lifetime"][name] != expected:
            raise RuntimeError(f"Expected primary {name}={expected}")
    by_id = {r["id"]: r for r in reports}
    if set(by_id) != {split, primary_loss} or other_loss in json.dumps(reports):
        raise RuntimeError("The comparison changed the primary row set")
    for row in reports:
        if (row["pipeline"] != "tenant-onboarding" or row["missing"] != ["owner-access"]
                or row["mask"] != f"{11:#034b}"):
            raise RuntimeError("Expected a missing owner role in the primary log")
    match = by_id[split].get("match", {})
    if (match.get("primary") != 1 or match.get("other") != 1 or not match.get("at")
            or match.get("mask") != f"{4:#034b}"
            or match.get("missing") != ["workspace-created", "schema-ready"]
            or "match" in by_id[primary_loss]):
        raise RuntimeError("Expected exactly one matching UUID and complementary masks")


def run(work, server, ui, examples, keep_open):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(examples))
    from routing import PIPELINE, SPLIT, send
    from tenant_onboarding import exercise_signup

    config = json.loads((examples / "config.json").read_text())
    config["pipelines"] = [p for p in config["pipelines"] if p["name"] == PIPELINE]
    config["pipelines"][0]["max_seconds_to_reach_end"] = WINDOW
    with ExitStack() as stack:
        targets, logs, children = [], [], []
        for name in ("primary", "other"):
            directory = work / name
            directory.mkdir()
            (directory / "config.json").write_text(json.dumps(config))
            logs.append(directory / "nomarch.log")
            child, endpoint = stack.enter_context(listener([server], logs[-1]))
            children.append(child)
            targets.append("http://" + endpoint)
        started = time.monotonic()
        command = [ui, "-listen", LOCAL, "-interval", "2s", "-nomarch", targets[0],
                   "-config", work / "primary/config.json", "-reports", logs[0],
                   "-compare-reports", logs[1]]
        child, address = stack.enter_context(listener(command, work / "ui.log"))
        children.append(child)
        sample(address, 0)
        time.sleep(max(0, started + WINDOW + 0.1 - time.monotonic()))
        if any(process.poll() is not None for process in children):
            raise RuntimeError("An example process stopped before check-ins")
        send(targets)
        _, primary_loss = exercise_signup(targets[0])
        _, other_loss = exercise_signup(targets[1])
        check(address, SPLIT, primary_loss, other_loss)
        print(f"Both logs     {SPLIT} · 1011 and 0100")
        print(f"Primary only  {primary_loss} · 1011")
        print("Verified three completions and two losses on the primary, with one matching UUID.")
        if keep_open:
            print(f"Open http://{address}/#reports?pipeline={PIPELINE}", flush=True)
            print("Press Ctrl+C to stop all three processes.", flush=True)
            try:
                while all(process.poll() is None for process in children):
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
    for path in (server, ui, examples / "routing.py", examples / "tenant_onboarding.py"):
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
