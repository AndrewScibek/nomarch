"""Run sequential loopback HTTP trials on the pinned validation builds."""

import argparse
import csv
import ctypes
import hashlib
import http.client
import itertools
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

from measure import INPUTS, SCENARIOS, bodies, check_metrics, manifest, pipeline

NATIVE_ROUNDS = range(1, 13)
ORDERS = tuple(itertools.permutations(("control", "candidate", "repeat")))
FIELDS = ("round", "policy", "case", "build", "posts", "checkins", "body_bytes",
          "send_ns", "cpu_ns", "p50_ns", "p95_ns", "p99_ns", "metadata_lines",
          "metadata_bytes", "requests_sha256", "sha256")
TICK = re.compile(rb'pipeline "p": added (\d+), updated (\d+), completed (\d+), '
                  rb'expired (\d+), incomplete (\d+), suppressed (\d+)$')


def order(n):
    cases = list(SCENARIOS)
    random.Random(3700 + n).shuffle(cases)
    for policy, name in cases:
        index = (SCENARIOS.index((policy, name)) + n - 1) % len(ORDERS)
        for build in ORDERS[index]:
            yield policy, name, build


def post_count(policy, name):
    if name in ("batch", "tagged"):
        return 640
    if name in ("many", "escaped", "wide", "long"):
        # When batch output is enabled, keep even the largest bursts
        # within the processor's 64-slot queue.
        return 64 if policy == "on" else 256
    return 2400


def requests_for(policy, name):
    count = post_count(policy, name)
    width, _ = INPUTS[name]
    first = next(bodies(name))
    start = first.index(b'["')
    end = first.index(b']', start)
    # All UUIDs have the same length. Serialize the tags only once.
    for offset in range(1, width * count + 1, width):
        ids = b'","'.join(str(uuid.UUID(int=i)).encode() for i in range(offset, offset + width))
        yield first[:start + 2] + ids + first[end - 1:]


def fingerprint(requests):
    digest = hashlib.sha256()
    for body in requests:
        digest.update(body)
    return digest.hexdigest()


def batch_output(requests, policy, name):
    tags = INPUTS[name][1]
    if policy != "on" or not tags:
        return
    # The three enabled scenarios with tags each use one printable ASCII
    # key, so the debug formatter and json.dumps give the same text.
    suffix = b"] meta " + json.dumps(tags).encode() + b"\n"
    for body in requests:
        ids = body.split(b'["', 1)[1].split(b'"]', 1)[0]
        yield b"[" + ids.replace(b'","', b", ") + suffix


def verify(log, requests, policy, name):
    log.seek(0)
    expected = batch_output(requests, policy, name)
    totals = [0] * 6
    lines = bytes_logged = 0
    for line in log:
        if b"panicked" in line or b" event id " in line or not line.endswith(b"\n"):
            raise ValueError("invalid server log or unexpected individual report")
        if b" event ids " in line:
            if line.split(b" event ids ", 1)[1] != next(expected, None):
                raise ValueError("unexpected metadata or wrong batch order")
            lines += 1
            bytes_logged += len(line)
        elif match := TICK.search(line):
            totals = [a + int(b) for a, b in zip(totals, match.groups())]
    size = len(requests) * INPUTS[name][0]
    if next(expected, None) is not None or totals != [size, 0, size, 0, 0, 0]:
        raise ValueError(f"missing batch output or wrong totals {totals}")
    return lines, bytes_logged


def send(process, log, requests, policy, count):
    deadline = time.monotonic() + 15
    while not (match := re.search(rb"listening on 127\.0\.0\.1:(\d+)\n", os.pread(log.fileno(), 4096, 0))):
        if process.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError("server did not start")
        time.sleep(.01)
    conn = http.client.HTTPConnection("127.0.0.1", int(match[1]), timeout=15)
    try:
        conn.request("GET", "/")
        response = conn.getresponse()
        if response.status != 200 or json.loads(response.read())["service_id"] != "nomarch":
            raise ValueError("invalid health response")
        clock = ctypes.c_int()
        error = ctypes.CDLL(None).clock_getcpuclockid(process.pid, ctypes.byref(clock))
        if error:
            raise OSError(error, os.strerror(error))
        latencies = []
        cpu = time.clock_gettime_ns(clock.value)
        start = time.perf_counter_ns()
        for payload in requests:
            before = time.perf_counter_ns()
            conn.request("POST", "/events", payload, {"Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200 or response.read() != b"{}":
                raise RuntimeError(f"batch not admitted, HTTP {response.status}")
            latencies.append(time.perf_counter_ns() - before)
        elapsed = time.perf_counter_ns() - start
        # The worker publishes totals once per second. Include the drain
        # in process CPU and keep this wait outside the submission timer.
        time.sleep(1.28)
        cpu = time.clock_gettime_ns(clock.value) - cpu
        conn.request("GET", "/metrics")
        check_metrics(conn.getresponse(), policy, count)
    finally:
        conn.close()
    latencies.sort()
    return elapsed, cpu, *(latencies[(len(latencies) * q + 99) // 100 - 1] for q in (50, 95, 99))


def trial(args, policy, case, build, requests, sha):
    binary = args.directory.resolve() / ("control" if build == "repeat" else build)
    if hashlib.sha256(binary.read_bytes()).hexdigest() != sha:
        raise ValueError("executable differs from manifest")
    count = INPUTS[case][0] * len(requests)
    with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryFile() as log:
        work = Path(temp)
        (work / "nomarch").symlink_to(binary)
        config = dict(version="native", pipelines=[pipeline(p, policy) for p in ("p", "q")])
        (work / "config.json").write_text(json.dumps(config))
        env = dict(os.environ, NOMARCH_BIND="127.0.0.1:0", LC_ALL="C")
        process = subprocess.Popen(["taskset", "-c", args.cpus, "./nomarch"], env=env,
                                   stdout=log, stderr=subprocess.PIPE, cwd=work)
        try:
            costs = send(process, log, requests, policy, count)
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                _, errors = process.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
        if process.returncode or errors:
            raise RuntimeError(f"unexpected process exit {process.returncode}, {errors[:300]!r}")
        logged = verify(log, requests, policy, case)
    return (args.round, policy, case, build, len(requests), count, len(requests[0]),
            *costs, *logged, fingerprint(requests), sha)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("round", type=int, choices=NATIVE_ROUNDS)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--cpus", required=True)
    parser.add_argument("--policy", choices=("off", "mixed", "on"))
    parser.add_argument("--case", choices=INPUTS)
    args = parser.parse_args()
    hashes = manifest(args.directory / "builds.txt")
    hashes["repeat"] = hashes["control"]
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(FIELDS)
    previous = None
    for policy, name, build in order(args.round):
        if (args.policy and args.policy != policy) or (args.case and args.case != name):
            continue
        if previous != (policy, name):
            requests = tuple(requests_for(policy, name))
            previous = policy, name
        out.writerow(trial(args, policy, name, build, requests, hashes[build]))
        sys.stdout.flush()
    if previous is None:
        parser.error("no matching scenario")
