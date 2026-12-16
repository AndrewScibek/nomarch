"""Measure both servers on the same local HTTP payloads under Valgrind."""

import argparse
import csv
import hashlib
import http.client
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import time
import uuid

REVISION = {
    "control": "edb7d3b5b34985706052c9715bd3d8d4ec944448",
    "candidate": "f8304132eab58453b684eb7960d602c1d1451436",
}
ROUNDS = range(1, 7)
TOOLS = ("memcheck", "cachegrind")
POSTS = 16
# Number of IDs per POST and the optional metadata map.
SHORT = {"suite": ["nightly", "unit"]}
INPUTS = {
    "absent": (1, None),
    "empty": (1, {}),
    "short": (1, SHORT),
    "medium": (1, {"id": ["CI-123"] * 128}),
    "many": (1, {"id": ["CI-123"] * 8192}),
    "escaped": (1, {"id": ["branch\nλ"] * 8192}),
    "wide": (1, {f"ref{i}": ["branch"] for i in range(1200)}),
    "long": (1, {"id": ["x" * 98304]}),
    "batch": (128, None),
    "tagged": (128, SHORT),
}
CONTROLS = ("absent", "short", "many", "batch", "tagged")
SCENARIOS = [(policy, name) for policy in ("off", "mixed", "on")
             for name in (INPUTS if policy == "off" else CONTROLS)]
FIELDS = ("round", "tool", "policy", "case", "build", "posts", "checkins", "body_bytes",
          "allocations", "frees", "allocated_bytes", "instructions", "sha256")


def plan(n, tool):
    pairs = list(SCENARIOS)
    random.Random(2700 + n + 100 * TOOLS.index(tool)).shuffle(pairs)
    for policy, name in pairs:
        swapped = (n + SCENARIOS.index((policy, name)) + TOOLS.index(tool)) % 2
        for build in (reversed(REVISION) if swapped else REVISION):
            yield policy, name, build


def manifest(path):
    hashes = {}
    for line in path.read_text().splitlines():
        build, revision, sha = line.split()
        if build in hashes or REVISION.get(build) != revision or not re.fullmatch("[a-f0-9]{64}", sha):
            raise ValueError("invalid build manifest")
        hashes[build] = sha
    if len(set(hashes.values())) != 2:
        raise ValueError("expected two different builds")
    return hashes


def bodies(case):
    size, tags = INPUTS[case]
    for start in range(1, POSTS * size + 1, size):
        ids = [str(uuid.UUID(int=i)) for i in range(start, start + size)]
        payload = dict(pipeline="p", service="a", events=ids)
        if tags is not None:
            payload["meta"] = tags
        yield json.dumps(payload, separators=(",", ":")).encode()


def pipeline(name, policy):
    return dict(name=name, max_seconds_to_reach_end=600, max_tracked_events=100000,
                log_completions=False, log_metadata=policy == "on" or (policy == "mixed" and name == "q"),
                services=[dict(name="a", required=True, children=[])])


def check_metrics(response, policy, count):
    lines = response.read().decode().splitlines()
    expected = dict(metadata_logging_enabled=int(policy == "on"), completion_logging_enabled=0,
                    events_added_total=count, events_completed_total=count, tracked_events=count,
                    queued_batches=0, events_updated_total=0, events_incomplete_total=0,
                    queue_full_total=0, limit_rejected_total=0, unavailable_total=0)
    for key, value in expected.items():
        sample = f'nomarch_{key}{{pipeline="p"}} {value}'
        if response.status != 200 or lines.count(sample) != 1:
            raise ValueError(f"missing {sample}")
    idle = f'nomarch_metadata_logging_enabled{{pipeline="q"}} {int(policy != "off")}'
    if lines.count(idle) != 1:
        raise ValueError("idle pipeline has the wrong metadata setting")


def send(process, log, requests, policy, count):
    deadline = time.monotonic() + 30
    while not (match := re.search(rb"listening on 127\.0\.0\.1:(\d+)\n", os.pread(log.fileno(), 4096, 0))):
        if process.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError("server did not start")
        time.sleep(.02)
    conn = http.client.HTTPConnection("127.0.0.1", int(match[1]), timeout=30)
    try:
        conn.request("GET", "/")
        if json.loads(conn.getresponse().read())["service_id"] != "nomarch":
            raise ValueError("unexpected health response")
        for body in requests:
            conn.request("POST", "/events", body, {"Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200 or response.read() != b"{}":
                raise RuntimeError("batch not admitted")
        # The processors publish local counters once a second.
        time.sleep(1.28)
        conn.request("GET", "/metrics")
        check_metrics(conn.getresponse(), policy, count)
    finally:
        conn.close()


def profile(tool, text):
    if tool == "memcheck":
        match = re.search(r"total heap usage: ([\d,]+) allocs, ([\d,]+) frees, ([\d,]+) bytes allocated", text)
        if not match or "ERROR SUMMARY: 0 errors" not in text:
            raise ValueError("invalid Memcheck result")
        return [int(x.replace(",", "")) for x in match.groups()] + [""]
    match = re.search(r"I +refs: +([\d,]+)", text)
    if not match:
        raise ValueError("invalid Cachegrind result")
    return ["", "", "", int(match[1].replace(",", ""))]


def trial(args, policy, case, build, sha):
    binary = args.directory.resolve() / build
    if hashlib.sha256(binary.read_bytes()).hexdigest() != sha:
        raise ValueError(f"binary does not match manifest for {build}")
    tool = args.tool
    requests = tuple(bodies(case))
    count = INPUTS[case][0] * len(requests)
    with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryFile() as log:
        work = Path(temp)
        (work / "nomarch").symlink_to(binary)
        config = dict(version="probe", pipelines=[pipeline(name, policy) for name in ("p", "q")])
        (work / "config.json").write_text(json.dumps(config))
        options = ["--leak-check=no", "--error-exitcode=77"] if tool == "memcheck" else [
            "--cachegrind-out-file=cachegrind.out"]
        command = ["taskset", "-c", args.cpu, "valgrind", "--tool=" + tool,
                   "--log-file=details.log", *options, "./nomarch"]
        env = dict(os.environ, NOMARCH_BIND="127.0.0.1:0", LC_ALL="C")
        process = subprocess.Popen(command, cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            send(process, log, requests, policy, count)
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
        log.seek(0)
        output = log.read()
        if process.returncode or b"panicked" in output or b" event id " in output:
            raise RuntimeError(f"unexpected exit or event report from {build}")
        expected = len(requests) if policy == "on" and INPUTS[case][1] else 0
        if output.count(b" event ids ") != expected:
            raise RuntimeError("unexpected metadata line count")
        measurements = profile(tool, (work / "details.log").read_text())
    return (args.round, tool, policy, case, build, len(requests), count,
            len(requests[0]), *measurements, sha)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("round", type=int, choices=ROUNDS)
    parser.add_argument("tool", choices=TOOLS)
    parser.add_argument("directory", type=Path, help="directory with control, candidate and builds.txt")
    parser.add_argument("--cpu", required=True, help="one Linux CPU number for each server")
    parser.add_argument("--policy", choices=("off", "mixed", "on"))
    parser.add_argument("--case", choices=INPUTS)
    args = parser.parse_args()
    hashes = manifest(args.directory / "builds.txt")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(FIELDS)
    for policy, case, build in plan(args.round, args.tool):
        if (args.policy and policy != args.policy) or (args.case and case != args.case):
            continue
        writer.writerow(trial(args, policy, case, build, hashes[build]))
        sys.stdout.flush()
