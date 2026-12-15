"""Measure the CPU and wait time of webhook batches on Linux. Print CSV to stdout."""

import argparse
from contextlib import closing, contextmanager
import csv
import ctypes
import http.client
import math
import os
from pathlib import Path
from random import Random
import signal
import sys
import tempfile
import time
from urllib.parse import urlsplit
import uuid

from batching import configuration, post, schedule, STEPS, verify
from simulate import DEFAULT_BINARY, running_server, terminate


PROFILES = {
    # Number of alerts, milliseconds between alerts, maximum IDs per request
    "burst": (4096, 0, (1, 8, 64, 512)),
    "steady": (512, 2, (1, 4, 64)),
}
WAIT_MS = 10


def workload(profile, trial):
    count, spacing, _ = PROFILES[profile]
    rng = Random(2300 + trial)
    events = [str(uuid.UUID(int=rng.getrandbits(128), version=4)) for _ in range(count)]
    stream = [(i * spacing, step, event) for i, event in enumerate(events) for step in STEPS]
    return events, stream


def p95(values):
    return round(sorted(values)[math.ceil(0.95 * len(values)) - 1] / 1e6, 5)


def process_clock(pid):
    clock = ctypes.c_int()
    status = ctypes.CDLL(None).clock_getcpuclockid(pid, ctypes.byref(clock))
    if status:
        raise OSError(status, os.strerror(status))
    return clock.value


@contextmanager
def isolated(binary, directory, client_cpu):
    affinity = os.sched_getaffinity(0)
    try:
        if client_cpu is not None:
            # Spawn Nomarch with the other CPUs. Only the client moves.
            os.sched_setaffinity(0, affinity - {client_cpu})
        with running_server(binary, configuration(120), directory) as server:
            if client_cpu is not None:
                os.sched_setaffinity(0, {client_cpu})
            yield server
    finally:
        if client_cpu is not None:
            os.sched_setaffinity(0, affinity)


def measure(binary, client_cpu, events, stream, limit):
    # Keep encoding and UUID generation outside the timed section. Reuse a
    # single HTTP connection and wait for each response before sending more.
    calls = [(batch, batch.body()) for batch in schedule(stream, limit, WAIT_MS)]
    latencies, delays = [], []
    with tempfile.TemporaryDirectory() as work:
        with isolated(binary, Path(work), client_cpu) as (child, origin, log):
            with closing(http.client.HTTPConnection(urlsplit(origin).netloc, timeout=5)) as conn:
                conn.request("GET", "/")
                health = conn.getresponse()
                if health.status != 200 or b"nomarch" not in health.read():
                    raise RuntimeError("Nomarch failed its health check")
                clock = process_clock(child.pid)
                time.sleep(0.05)
                cpu_start = time.clock_gettime_ns(clock)
                start = time.perf_counter_ns()
                for batch, body in calls:
                    due = start + batch.due_ms * 1_000_000
                    remaining = due - time.perf_counter_ns()
                    if remaining > 0:
                        time.sleep(remaining / 1e9)
                    sent = time.perf_counter_ns()
                    post(conn, body)
                    end = time.perf_counter_ns()
                    latencies.append(end - sent)
                    delays.extend(end - start - ready * 1_000_000 for ready, _ in batch.rows)
                # A capped POST acknowledges admission before processing
                # finishes. Allow the last batch to reach the report file.
                time.sleep(0.02)
                cpu_ns = time.clock_gettime_ns(clock) - cpu_start
                verify(conn, log, events, len(calls), incomplete=False)
    if len(delays) != len(stream) or min(delays) < 0:
        raise RuntimeError("Unexpected schedule or early acknowledgement")
    return {
        "alerts": len(events), "observations": len(stream), "requests": len(calls),
        "max_ids": limit, "max_wait_ms": WAIT_MS,
        "body_bytes": sum(len(body) for _, body in calls),
        "server_cpu_ns": cpu_ns, "wall_ns": end - start,
        "request_p95_ms": p95(latencies), "ready_to_ack_p95_ms": p95(delays),
    }


def run(args):
    writer = None
    for trial in range(1, args.trials + 1):
        for profile, (_, _, limits) in PROFILES.items():
            events, stream = workload(profile, trial)
            order = limits if trial % 2 else limits[::-1]
            for position, limit in enumerate(order, 1):
                result = measure(args.binary, args.client_cpu, events, stream, limit)
                row = dict(profile=profile, trial=trial, position=position, **result)
                if writer is None:
                    writer = csv.DictWriter(sys.stdout, fieldnames=row, lineterminator="\n")
                    writer.writeheader()
                writer.writerow(row)
                sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    parser.add_argument("--trials", type=int, default=2, help="rounds of all seven cases")
    parser.add_argument("--client-cpu", type=int, help="reserve a CPU from the current affinity set for Python")
    args = parser.parse_args()
    args.binary = args.binary.resolve()
    if not args.binary.is_file():
        parser.error("build the server at the repository root with 'cargo build --release --locked' or pass --binary")
    if not sys.platform.startswith("linux"):
        parser.error("measuring server CPU requires Linux")
    if args.trials < 1:
        parser.error("choose at least one trial")
    affinity = os.sched_getaffinity(0)
    if args.client_cpu is not None and (args.client_cpu not in affinity or len(affinity) < 2):
        parser.error("choose a client CPU from the current affinity set and leave one for Nomarch")
    try:
        run(args)
    except KeyboardInterrupt:
        parser.exit(130, "Stopped the measurement.\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
