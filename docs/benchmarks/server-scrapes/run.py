"""Measure live loopback scrapes while independently checking every pipeline sample."""

import argparse
import csv
import ctypes
import hashlib
import http.client
import itertools
import json
import math
import os
from pathlib import Path
import random
import re
from statistics import median
import subprocess
import sys
import tempfile
import time


SCRAPES = {2: 400, 32: 160, 128: 80}
PERIODS = (0, 5, 1)
WARMUP = 10
REVISIONS = {
    "control": "38eb321ac59caacaf7bd6467b9a4ee9e7195e84d",
    "candidate": "f2d6c9de407796f6e912d2c770c764e2694abb67",
}
ROUNDS = 12
LABELS = tuple(REVISIONS)
CPU = re.compile(rb"^process_cpu_seconds_total (\S+)$", re.M)


def manifest(path):
    builds = {}
    for line in path.read_text().splitlines():
        name, revision, sha = line.split()
        if name in builds or REVISIONS.get(name) != revision or not re.fullmatch("[0-9a-f]{64}", sha):
            raise ValueError(f"invalid build record: {line}")
        builds[name] = sha
    if len(set(builds.values())) != len(LABELS):
        raise ValueError("expected two distinct executable hashes")
    return builds


def schedule(number):
    groups = list(itertools.product(SCRAPES, PERIODS))
    order = list(enumerate(groups))
    random.Random(20260400 + number).shuffle(order)
    for i, (pipelines, period) in order:
        for label in LABELS if (number + i) % 2 else reversed(LABELS):
            yield pipelines, period, label


def setup(n):
    pipelines = [dict(name=f"worker-{i:03}", max_seconds_to_reach_end=60,
                      max_tracked_events=1, log_completions=False, log_metadata=False,
                      services=[dict(name="begin", required=True, children=[])]) for i in range(n)]
    last = pipelines[-1]["name"]
    payload = dict(pipeline=last, service="begin",
                   events=["00000000-0000-4000-8000-000000000001",
                           "00000000-0000-4000-8000-000000000002"])
    return dict(version="scrape", pipelines=pipelines), json.dumps(payload).encode(), last


def wait(server, log):
    for _ in range(1000):
        line = os.pread(log.fileno(), 8192, 0)
        match = re.search(rb"listening on 127\.0\.0\.1:(\d+)\n", line)
        if match:
            return http.client.HTTPConnection("127.0.0.1", int(match[1]), timeout=10)
        if server.poll() is not None:
            break
        time.sleep(0.01)
    raise RuntimeError("server did not start", line)


def clock_for(pid):
    clock = ctypes.c_int()
    code = ctypes.CDLL(None).clock_getcpuclockid(pid, ctypes.byref(clock))
    if code:
        raise OSError(code, os.strerror(code))
    return lambda: time.clock_gettime_ns(clock.value)


def rss(pid):
    maps = Path(f"/proc/{pid}/smaps_rollup").read_bytes()
    return int(re.search(rb"^Rss:\s+(\d+) kB", maps, re.M)[1])


def get(conn):
    start = time.perf_counter_ns()
    conn.request("GET", "/metrics")
    response = conn.getresponse()
    body = response.read()
    elapsed = time.perf_counter_ns() - start
    if response.status != 200 or not response.getheader("Content-Type", "").startswith("text/plain"):
        raise ValueError("unexpected metrics response")
    return elapsed, body


def reject(conn, payload):
    conn.request("POST", "/events", payload, {"Content-Type": "application/json"})
    response = conn.getresponse()
    result = json.loads(response.read())
    if (response.status != 503 or response.getheader("Retry-After") != "1"
            or result != {"error": "pipeline event limit reached"}):
        raise ValueError("expected an ID limit rejection")


def split(body, previous):
    i = body.index(b"# HELP process_")
    samples = CPU.findall(body, i)
    if len(samples) != 1:
        raise ValueError("expected exactly one process CPU reading")
    cpu = float(samples[0])
    if not math.isfinite(cpu) or cpu <= previous:
        raise ValueError("process CPU did not advance")
    return body[:i], cpu


def exercise(conn, pid, n, period, payload, last):
    clock = clock_for(pid)
    prefix, cpu = split(get(conn)[1], 0)
    series = ('nomarch_limit_rejected_total{pipeline="' + last + '"} ').encode()
    head, marker, tail = prefix.partition(series + b"0\n")
    if not marker or prefix.count(b"nomarch_limit_rejected_total{") != n:
        raise ValueError("unexpected pipeline count or initial value")
    before = head + series
    after = b"\n" + tail
    expected = prefix
    observed = 0
    latencies = []
    scraped_ns = total_bytes = 0
    for index in range(1 - WARMUP, SCRAPES[n] + 1):
        if index == 1:
            warm_rejections = observed
            cold = rss(pid)
            started = clock()
        if period and index % period == 0:
            reject(conn, payload)
            observed += 1
            expected = before + str(observed).encode() + after
        # Time each GET separately. Also record the whole sequence with
        # the intervening POSTs and client-side checks.
        t = clock()
        elapsed, body = get(conn)
        end = clock()
        current, cpu = split(body, cpu)
        if current != expected:
            raise ValueError(f"sample changed unexpectedly at scrape {index}, rejection {observed}")
        if index > 0:
            scraped_ns += end - t
            total_bytes += len(body)
            latencies.append(elapsed)
    total_cpu = end - started
    runs = len(latencies)
    return dict(scrapes=runs, rejections=observed - warm_rejections,
                pipeline_sha256=hashlib.sha256(prefix).hexdigest(),
                last_sha256=hashlib.sha256(current).hexdigest(), body_bytes=total_bytes,
                get_cpu_us=round(scraped_ns / runs / 1000, 3), total_cpu_us=round(total_cpu / runs / 1000, 3),
                p50_us=round(median(latencies) / 1000, 3),
                p95_us=round(sorted(latencies)[math.ceil(runs * 0.95) - 1] / 1000, 3),
                warm_KiB=cold, end_KiB=rss(pid))


def trial(binary, cpus, n, period):
    with (tempfile.TemporaryDirectory() as folder, tempfile.TemporaryFile() as log,
          tempfile.TemporaryFile() as errors):
        config, payload, last = setup(n)
        Path(folder, "config.json").write_text(json.dumps(config))
        server = subprocess.Popen(
            ["taskset", "-c", cpus, binary.resolve()], cwd=folder, stdout=log, stderr=errors,
            env={**os.environ, "NOMARCH_BIND": "127.0.0.1:0"},
        )
        try:
            conn = wait(server, log)
            try:
                result = exercise(conn, server.pid, n, period, payload, last)
            finally:
                conn.close()
        finally:
            server.terminate()
            try:
                status = server.wait(10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
                raise
            if status or errors.tell():
                errors.seek(0)
                raise RuntimeError(status, errors.read())
        return result


def run(args):
    builds = {label: args.directory / label for label in LABELS}
    hashes = manifest(args.directory / "builds.txt")
    for label, binary in builds.items():
        if hashlib.sha256(binary.read_bytes()).hexdigest() != hashes[label]:
            raise ValueError(f"{label} differs from builds.txt")
    writer = None
    for number in range(1, args.rounds + 1):
        for n, period, label in schedule(number):
            result = trial(builds[label], args.server_cpus, n, period)
            if hashlib.sha256(builds[label].read_bytes()).hexdigest() != hashes[label]:
                raise ValueError(f"{label} changed during measurement")
            row = dict(round=number, pipelines=n, period=period, build=label, binary_sha256=hashes[label], **result)
            if writer is None:
                writer = csv.DictWriter(sys.stdout, fieldnames=row, lineterminator="\n")
                writer.writeheader()
            writer.writerow(row)
            sys.stdout.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--server-cpus", required=True)
    parser.add_argument("--rounds", type=int, choices=range(1, ROUNDS + 1), default=ROUNDS)
    run(parser.parse_args())
