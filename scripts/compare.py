#!/usr/bin/env python3
"""Compare Linux release binaries over loopback, including work after HTTP 200."""

import argparse
import csv
import ctypes
import http.client
import json
import math
import os
from pathlib import Path
import random
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import uuid


LAYOUTS = ("compact", "spaced", "pretty", "meta-first", "meta-last")


# Explicit settings require a server that can confirm what it loaded.
# Without --logging we preserve the original legacy comparison and CSV.
LOGGING = {
    "all": (True, True),
    "completions": (True, False),
    "metadata": (False, True),
    "losses": (False, False),
}


def check_logging(policy, scrape):
    for name, enabled in zip(("completion", "metadata"), LOGGING[policy]):
        prefix = f'nomarch_{name}_logging_enabled{{pipeline="active"}} '.encode()
        samples = [line for line in scrape.splitlines() if line.startswith(prefix)]
        if samples != [prefix + (b"1" if enabled else b"0")]:
            raise RuntimeError(f"server did not confirm {name} logging for --logging {policy}")


def encode_batch(service, events, layout):
    payload = {"pipeline": "active", "service": service, "events": events}
    if layout == "pretty":
        return json.dumps(payload, indent=2).encode()
    if layout == "spaced":
        return json.dumps(payload).encode()
    meta = {"tags": ["job[1]", "test"]}
    if layout == "meta-first":
        payload = {"meta": meta, **payload}
    elif layout == "meta-last":
        payload["meta"] = meta
    return json.dumps(payload, separators=(",", ":")).encode()


def workload(args):
    rng = random.Random(42)
    ids = [str(uuid.UUID(int=rng.getrandbits(128))) for _ in range(args.events)]
    expected = {value.encode() for value in ids}
    if len(expected) != args.events:
        raise ValueError("duplicate input UUID")

    def body(service, batch):
        return encode_batch(service, batch, args.layout)

    bodies = []
    for start in range(0, len(ids), args.batch):
        batch = ids[start:start + args.batch]
        bodies.append(body("a", batch))
        if args.mode == "complete":
            bodies.append(body("b", batch))
    if args.mode == "shuffled":
        rng.shuffle(ids)
        for start in range(0, len(ids), args.batch):
            bodies.append(body("b", ids[start:start + args.batch]))
    return bodies, expected


LEGACY_TICK = re.compile(
    rb'expired (\d+) events, added (\d+) events, updated \d+ events for pipeline "active"$'
)
TICK = re.compile(
    rb'pipeline "active": added (\d+), updated (\d+), completed (\d+), '
    rb'expired (\d+), incomplete (\d+), suppressed (\d+)$'
)


def metadata_record(body):
    # The two metadata layouts use a single key and printable ASCII values.
    # UUIDs in the log are in request order, without JSON string quotes.
    data = json.loads(body)
    ids = ", ".join(data["events"])
    return f'[{ids}] meta {json.dumps(data["meta"])}\n'.encode()


def verify(log, mode, expected, end_offset, metadata=(), *, log_completions=True):
    # Both generations print one summary per active tick. Legacy updates
    # coalesce on a tick, so only its added and expired totals are comparable.
    missing = mode == "missing"
    want_reports = missing or (log_completions and mode in ("complete", "shuffled"))
    remaining = expected.copy() if want_reports else set()
    event_bytes = metadata_bytes = 0
    added = updated = completed = expired = incomplete = suppressed = 0
    legacy = current = False
    unnamed = False
    logged = 0
    while log.tell() < end_offset:
        line = log.readline()
        if not line.endswith(b"\n") or b"panicked" in line:
            raise RuntimeError(f"invalid log line {line!r}")
        if b" event ids " in line:
            record = line.split(b" event ids ", 1)[1]
            if logged == len(metadata) or record != metadata_record(metadata[logged]):
                raise RuntimeError(f"unexpected metadata record at batch {logged + 1}")
            logged += 1
            metadata_bytes += len(line)
        elif b" event id " in line:
            record = line.split(b" event id ", 1)[1]
            key, description = record.split(b" ", 1)
            action = b"did not complete" if missing else b"completed"
            prefix = action + b' pipeline "active" : '
            if not description.startswith(prefix):
                raise RuntimeError(line)
            mask, _, suffix = description[len(prefix):].rstrip().partition(b" ")
            if int(mask, 2) != (1 if missing else 3) or key not in remaining:
                raise RuntimeError(f"unexpected report {record!r}")
            if suffix and (not missing or suffix != b'missing ["b"]'):
                raise RuntimeError(f"unexpected missing services {record!r}")
            unnamed |= missing and not suffix
            remaining.remove(key)
            event_bytes += len(line)
        elif match := LEGACY_TICK.search(line):
            legacy = True
            expired += int(match[1])
            added += int(match[2])
        elif match := TICK.search(line):
            current = True
            added += int(match[1])
            updated += int(match[2])
            completed += int(match[3])
            expired += int(match[4])
            incomplete += int(match[5])
            suppressed += int(match[6])
        elif b"expired " in line:
            raise RuntimeError(f"unrecognized summary {line!r}")
    if log.tell() != end_offset:
        raise RuntimeError("report crossed a measurement boundary")
    n = len(expected)
    if remaining or expired != n or added != n or legacy == current:
        raise RuntimeError(f"{len(remaining)} missing reports, {added} added, {expired} expiries")
    if current:
        if logged != len(metadata):
            raise RuntimeError(f"{len(metadata) - logged} missing metadata records")
        successes = n if mode in ("complete", "shuffled") else 0
        counts = updated, completed, incomplete, suppressed
        if unnamed or counts != (successes, successes, n if missing else 0, n if mode == "ingest" else 0):
            raise RuntimeError(f"incorrect per-pipeline counts or missing services {counts}")
    return event_bytes, metadata_bytes


def processor_sample(pid):
    # Each of the two pipelines has an unnamed processor thread, which
    # inherits the executable name on Linux. Actix names its own threads.
    tasks = Path("/proc") / str(pid) / "task"
    name = (tasks / str(pid) / "comm").read_bytes()
    times = {
        thread.name: int((thread / "schedstat").read_bytes().split()[0])
        for thread in tasks.iterdir()
        if thread.name != str(pid) and (thread / "comm").read_bytes() == name
    }
    if len(times) != 2:
        raise RuntimeError(f"expected two pipeline processor threads, found {len(times)}")
    return times


def processor_delta(start, end):
    if start.keys() != end.keys():
        raise RuntimeError("processor threads changed during measurement")
    values = [end[key] - start[key] for key in start]
    if min(values) < 0 or not sum(values):
        raise RuntimeError("invalid processor CPU sample")
    return sum(values)


def sample(pid, clock):
    proc = Path("/proc") / str(pid)
    status = (proc / "status").read_text()
    return {
        "cpu": time.clock_gettime_ns(clock),
        "writes": int(re.search(r"syscw:\s+(\d+)", (proc / "io").read_text())[1]),
        "rss": int(re.search(r"VmRSS:\s+(\d+)", status)[1]),
        "peak": int(re.search(r"VmHWM:\s+(\d+)", status)[1]),
    }


def send(conn, bodies, log, args):
    if args.align:
        # A legacy processor can drop reports when an unordered group
        # contains two integer timestamps. Give every binary the same
        # 900 ms before the next wall-clock boundary. Still verify all IDs.
        time.sleep((0.1 - time.time()) % 1)
    latencies = []
    offset = os.fstat(log.fileno()).st_size
    start = time.perf_counter_ns()
    for body in bodies:
        sent = time.perf_counter_ns()
        conn.request("POST", "/events", body, {"Content-Type": "application/json"})
        response = conn.getresponse()
        payload = response.read()
        finish = time.perf_counter_ns()
        if response.status != 200 or payload != b"{}":
            raise RuntimeError((response.status, payload))
        latencies.append(finish - sent)

    # The old implementation waits for expiry even for a complete ID.
    # A one-ID trial bounds time to visibility from sending its last step.
    deadline = finish / 1e9 + args.window + 2.5
    visible = None
    if (args.events == 1 and args.mode == "complete"
            and (not args.logging or LOGGING[args.logging][0])):
        while b" completed pipeline " not in os.pread(log.fileno(), 4096, offset):
            if time.perf_counter() >= deadline:
                raise RuntimeError("completion did not become visible")
            time.sleep(0.001)
        visible = (time.perf_counter_ns() - sent) / 1e6
    time.sleep(max(0, deadline - time.perf_counter()))
    return latencies, finish - start, visible


def measure(args, binary, bodies, expected):
    config = {
        "version": "probe",
        "pipelines": [
            {
                "name": name,
                "max_seconds_to_reach_end": args.window,
                "services": [
                    {"name": step, "required": True, "children": []} for step in "ab"
                ],
            }
            for name in ("active", "idle")
        ],
    }
    completions, metadata = True, True
    if args.logging:
        completions, metadata = LOGGING[args.logging]
        config["pipelines"][0].update(log_completions=completions, log_metadata=metadata)
    command = [binary.resolve()]
    if args.server_cpus:
        command = ["taskset", "-c", args.server_cpus, *command]
    with (tempfile.TemporaryDirectory() as root, tempfile.TemporaryFile() as log,
          tempfile.TemporaryFile() as errors):
        Path(root, "config.json").write_text(json.dumps(config))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            address, port = sock.getsockname()
        server = subprocess.Popen(
            command, cwd=root, stdout=log, stderr=errors,
            env=dict(os.environ, NOMARCH_BIND=f"{address}:{port}"),
        )
        conn = http.client.HTTPConnection(address, port, timeout=10)
        try:
            # Upstream suppresses completions as well as losses during startup.
            time.sleep(0.35 if args.mode == "ingest" else args.window + 2)
            if server.poll() is not None:
                log.seek(0)
                errors.seek(0)
                raise RuntimeError(log.read() + errors.read())
            conn.request("GET", "/")
            if json.loads(conn.getresponse().read())["service_id"] != "nomarch":
                raise RuntimeError("unexpected health response")
            if args.logging:
                conn.request("GET", "/metrics")
                response = conn.getresponse()
                if response.status != 200:
                    raise RuntimeError("cannot verify logging settings")
                check_logging(args.logging, response.read())
            # Process CPU time includes every worker and processor thread.
            clock = ctypes.c_int()
            err = ctypes.CDLL(None).clock_getcpuclockid(server.pid, ctypes.byref(clock))
            if err:
                raise OSError(err, os.strerror(err))
            latencies, visibility, offsets = [], [], []
            elapsed = 0
            if args.processor_cpu:
                processor_start = processor_sample(server.pid)
            before = sample(server.pid, clock.value)
            for cycle in range(args.cycles):
                if cycle:
                    # The keep-alive timeout can be shorter than the window.
                    conn.close()
                samples, duration, visible = send(conn, bodies, log, args)
                elapsed += duration
                latencies.extend(samples)
                if visible is not None:
                    visibility.append(visible)
                offsets.append(os.fstat(log.fileno()).st_size)
            after = sample(server.pid, clock.value)
            if args.processor_cpu:
                processor_ns = processor_delta(processor_start, processor_sample(server.pid))
            if errors.tell():
                errors.seek(0)
                raise RuntimeError(errors.read())
        finally:
            conn.close()
            server.terminate()
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
                raise
        if server.returncode:
            raise RuntimeError(f"server exited with {server.returncode}")
        # Old workers can panic on sender disconnect during SIGTERM after
        # all data have expired. Distinguish this from failures under load.
        errors.seek(0)
        shutdown = errors.read()
        if shutdown:
            print(binary, "stderr after SIGTERM:", shutdown.decode(errors="replace"),
                  file=sys.stderr, flush=True)
            if binary not in args.allow_shutdown_stderr:
                raise RuntimeError("unexpected diagnostics at shutdown")
        log.seek(0)
        tagged = bodies if metadata and args.layout.startswith("meta-") else ()
        report_bytes = metadata_bytes = 0
        for offset in offsets:
            reports, tags = verify(log, args.mode, expected, offset, tagged,
                                   log_completions=completions)
            report_bytes += reports
            metadata_bytes += tags
        trailing = log.read()
        if b" event id " in trailing or b" event ids " in trailing:
            raise RuntimeError("reports arrived outside the measurement interval")

    checkins = args.events * args.cycles * (2 if args.mode in ("complete", "shuffled") else 1)
    latencies.sort()
    result = {
        "checkins": checkins,
        "shutdown_stderr": int(bool(shutdown)),
        "accepted_per_s": round(checkins * 1e9 / elapsed),
        "p95_ms": round(latencies[math.ceil(0.95 * len(latencies)) - 1] / 1e6, 4),
        "cpu_ns_per_checkin": round((after["cpu"] - before["cpu"]) / checkins, 2),
        "writes": after["writes"] - before["writes"],
        "idle_KiB": before["rss"],
        # Linux's RSS counters can lag or be adjusted between reads.
        "peak_KiB": max(before["peak"], before["rss"], after["peak"], after["rss"]),
        "drained_KiB": after["rss"],
    }
    if args.processor_cpu:
        result["processor_ns_per_checkin"] = round(processor_ns / checkins, 2)
    if args.logging:
        result.update(report_bytes=report_bytes, metadata_bytes=metadata_bytes)
    if visibility:
        result["visible_ms"] = round(statistics.median(visibility), 4)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binaries", nargs="+", type=Path)
    parser.add_argument("--mode", choices=("complete", "missing", "ingest", "shuffled"),
                        default="complete")
    parser.add_argument("--events", type=int, default=100000)
    parser.add_argument("--batch", type=int, default=2500)
    parser.add_argument("--layout", choices=LAYOUTS, default="compact",
                        help="JSON formatting or position of a nonempty metadata array")
    parser.add_argument("--logging", choices=LOGGING,
                        help="set and verify active pipeline outputs, count report and metadata bytes")
    parser.add_argument("--window", type=int, default=2)
    parser.add_argument("--trials", type=int, default=3, help="fresh processes per binary")
    parser.add_argument("--cycles", type=int, default=1, help="bursts per process")
    parser.add_argument("--allow-shutdown-stderr", action="append", default=[], type=Path,
                        metavar="BINARY", help="record shutdown diagnostics for a legacy binary")
    parser.add_argument("--align", action="store_true",
                        help="start each burst 100 ms into a wall-clock second")
    parser.add_argument("--server-cpus", help="optional taskset CPU list for each server")
    parser.add_argument("--processor-cpu", action="store_true",
                        help="also measure the two pipeline processors via Linux schedstat")
    args = parser.parse_args()
    if min(args.events, args.batch, args.window, args.trials, args.cycles) < 1 or args.batch > 13000:
        parser.error("use positive counts and at most 13,000 IDs per batch")
    if args.mode == "ingest" and args.cycles != 1:
        parser.error("the ingest workload depends on the startup window")
    if len(set(args.binaries)) != len(args.binaries):
        parser.error("specify each binary once")
    bodies, expected = workload(args)
    if any(len(body) > 512 * 1024 for body in bodies):
        parser.error("a JSON body exceeds 512 KiB, reduce --batch")
    results = {binary: [] for binary in args.binaries}
    writer = csv.writer(sys.stdout, lineterminator="\n")
    header = True
    for trial in range(args.trials):
        offset = trial % len(args.binaries)
        for binary in args.binaries[offset:] + args.binaries[:offset]:
            result = measure(args, binary, bodies, expected)
            results[binary].append(result)
            if header:
                writer.writerow(["binary", "trial", *result])
                header = False
            writer.writerow([binary, trial + 1, *result.values()])
            sys.stdout.flush()
    for binary, rows in results.items():
        summary = []
        for key in rows[0]:
            values = [row[key] for row in rows]
            if key == "shutdown_stderr":
                summary.append(sum(values))
            else:
                summary.append(round(statistics.median(values), 5))
        writer.writerow([binary, "median", *summary])


if __name__ == "__main__":
    main()
