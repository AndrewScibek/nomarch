"""Run two attempts through each selected use case on a disposable loopback server."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import uuid

from report import report


HERE = Path(__file__).resolve().parent
WINDOW = 2


def exercise(base_url, pipeline):
    # A makes it through. B misses one required step, even if every optional
    # step succeeds. Repeating A at the last step keeps the totals identical.
    name = pipeline["name"]
    services = pipeline["services"]
    required = [i for i, service in enumerate(services) if service["required"]]
    last = required[-1]
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    for i, service in enumerate(services):
        if i != last:
            report(base_url, name, service["name"], [a, b])
    report(base_url, name, services[last]["name"], [a, a])
    mask = (1 << len(services)) - 1
    missing = services[last]["name"]
    return [
        f'event id {a} completed pipeline "{name}" : {mask:#034b}',
        f'event id {b} did not complete pipeline "{name}" : '
        f'{mask ^ (1 << last):#034b} missing ["{missing}"]',
    ]


def start_url(server, log):
    deadline = time.monotonic() + 10
    while server.poll() is None and time.monotonic() < deadline:
        match = re.search(r"listening on (127\.0\.0\.1:\d+)", log.read_text())
        if match:
            return "http://" + match[1]
        time.sleep(0.05)
    raise RuntimeError(f"Nomarch failed to start\n{log.read_text()}")


def run(binary, config, directory):
    for pipeline in config["pipelines"]:
        pipeline["max_seconds_to_reach_end"] = WINDOW
    (directory / "config.json").write_text(json.dumps(config))
    log = directory / "nomarch.log"
    with log.open("wb") as output:
        server = subprocess.Popen(
            [str(binary)], cwd=directory, stdout=output, stderr=subprocess.STDOUT,
            env=dict(os.environ, NOMARCH_BIND="127.0.0.1:0"),
        )
        try:
            url = start_url(server, log)
            print(f"Waiting {WINDOW}s for startup suppression to end on {url}...", flush=True)
            time.sleep(WINDOW + 0.1)
            expected = []
            for pipeline in config["pipelines"]:
                expected.extend(exercise(url, pipeline))
            time.sleep(WINDOW + 1.5)  # Include the next one-second expiry tick.
            if server.poll() is not None:
                raise RuntimeError(f"Nomarch stopped early\n{log.read_text()}")
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
                    raise
    actual = re.findall(r"^.*? (event id .*)$", log.read_text(), re.MULTILINE)
    if sorted(actual) != sorted(expected):
        raise RuntimeError(f"Expected {expected}\nReceived {actual}")
    for line in actual:
        print(line)
    print(f"Verified {len(actual)} reports across {len(config['pipelines'])} pipeline(s).")


def main():
    config = json.loads((HERE / "config.json").read_text())
    names = [p["name"] for p in config["pipelines"]]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=HERE.parents[1] / "target/release/nomarch")
    parser.add_argument("pipelines", nargs="*", help="Default is all of " + ", ".join(names))
    args = parser.parse_args()
    unknown = set(args.pipelines) - set(names)
    if unknown:
        parser.error("unknown pipeline(s) " + ", ".join(sorted(unknown)))
    if args.pipelines:
        config["pipelines"] = [p for p in config["pipelines"] if p["name"] in args.pipelines]
    binary = args.binary.resolve()
    if not binary.is_file():
        parser.error(f"missing {binary}, run 'cargo build --release --locked' or pass --binary")
    with tempfile.TemporaryDirectory() as work:
        run(binary, config, Path(work))


if __name__ == "__main__":
    main()
