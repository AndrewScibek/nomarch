"""Linux release-build comparison using disposable pipelines and loopback HTTP."""

import argparse
import ctypes
import http.client
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import tempfile
import time
import uuid


def process_clock(pid):
    # The child runs HTTP workers and processors on separate threads. Read
    # their combined CPU time without rounding short trials to /proc ticks.
    clock = ctypes.c_int()
    error = ctypes.CDLL(None).clock_getcpuclockid(pid, ctypes.byref(clock))
    if error:
        raise OSError(error, os.strerror(error))
    return clock.value


def sample(pid, clock):
    proc = Path("/proc") / str(pid)
    status = (proc / "status").read_text()
    io = (proc / "io").read_text()
    return {
        "rss": int(re.search(r"VmRSS:\s+(\d+)", status)[1]),
        "peak": int(re.search(r"VmHWM:\s+(\d+)", status)[1]),
        "cpu_ns": time.clock_gettime_ns(clock),
        "syscw": int(re.search(r"syscw:\s+(\d+)", io)[1]),
    }


def costs(idle, end, latencies, checkins, send_ns):
    # Wall throughput covers only the submission intervals. Server cost
    # includes work after acknowledgement, through the last expiry tick.
    cpu_ns = end["cpu_ns"] - idle["cpu_ns"]
    latencies.sort()
    return {
        "requests": len(latencies),
        "checkins": checkins,
        "accepted_checkins_per_s": round(checkins * 1e9 / send_ns, 2),
        "cpu_ms": cpu_ns / 1e6,
        "cpu_ns_per_checkin": round(cpu_ns / checkins, 2),
        "write_syscalls": end["syscw"] - idle["syscw"],
        **{
            f"http_p{q}_ms": round(latencies[math.ceil(len(latencies) * q / 100) - 1] / 1e6, 3)
            for q in (50, 95, 99)
        },
    }


def build_batches(events, batch_size, complete):
    batches = []
    checkins = 0
    for start in range(0, events, batch_size):
        ids = [str(uuid.UUID(int=i)) for i in range(start, min(start + batch_size, events))]
        for service in (["a", "b"] if complete else ["a"]):
            batches.append(json.dumps({
                "pipeline": "active", "service": service, "events": ids, "meta": {}
            }).encode())
            # A final partial batch contributes only the IDs it actually sends.
            checkins += len(ids)
    return batches, checkins


def measure(binary, port, batches, window, complete, cycles, checkins_per_cycle):
    config = {
        "version": "probe",
        "pipelines": [
            {
                "name": name,
                "max_seconds_to_reach_end": window,
                "services": [
                    {"name": step, "required": True, "children": []}
                    for step in ["a", "b"]
                ],
            }
            for name in ["active", "idle"]
        ],
    }
    with tempfile.TemporaryDirectory() as root, tempfile.TemporaryFile("w+") as log:
        Path(root, "config.json").write_text(json.dumps(config))
        server = subprocess.Popen(
            [binary.resolve()], cwd=root, stdout=log, stderr=subprocess.STDOUT,
            env=dict(os.environ, NOMARCH_BIND=f"127.0.0.1:{port}"),
        )
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            time.sleep(0.7)
            if server.poll() is not None:
                log.seek(0)
                raise RuntimeError(log.read())
            conn.request("GET", "/")
            if json.loads(conn.getresponse().read())["service_id"] != "nomarch":
                raise RuntimeError("unexpected service")
            # After warmup both versions emit a log line per completed ID.
            if complete:
                conn.close()
                time.sleep(window + 2)
            clock = process_clock(server.pid)
            idle = sample(server.pid, clock)
            latencies = []
            send_ns = 0
            for cycle in range(cycles):
                started = time.perf_counter_ns()
                for body in batches:
                    start = time.perf_counter_ns()
                    conn.request("POST", "/events", body, {"Content-Type": "application/json"})
                    response = conn.getresponse()
                    payload = response.read()
                    finished = time.perf_counter_ns()
                    if response.status != 200 or json.loads(payload) != {}:
                        raise RuntimeError((response.status, payload))
                    latencies.append(finished - start)
                send_ns += finished - started
                time.sleep(window + 2)
                end = sample(server.pid, clock)
                if cycles > 1:
                    print(binary, "cycle", cycle + 1, "drained_KiB", end["rss"], flush=True)
                conn.close()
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
        log.seek(0)
        expired = completed = 0
        for line in log:
            match = re.search(r"expired (\d+)", line)
            if match:
                expired += int(match[1])
            if " completed pipeline " in line:
                completed += 1
        return {
            **costs(idle, end, latencies, checkins_per_cycle * cycles, send_ns),
            "expired": expired,
            "completed": completed,
            "idle_KiB": idle["rss"],
            "peak_KiB": end["peak"],
            "drained_KiB": end["rss"],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binaries", nargs="+", type=Path)
    parser.add_argument("--port", default=38981, type=int)
    parser.add_argument("--trials", default=3, type=int)
    parser.add_argument("--events", default=300000, type=int)
    parser.add_argument("--batch", default=5000, type=int)
    parser.add_argument("--window", default=4, type=int)
    parser.add_argument("--cycles", default=1, type=int)
    parser.add_argument("--complete", action="store_true")
    args = parser.parse_args()
    if min(args.cycles, args.trials, args.events, args.batch, args.window) < 1:
        parser.error("counts and window must be positive")
    if args.batch > 13000 or not 1 <= args.port <= 65535:
        parser.error("use at most 13000 IDs per batch and a valid TCP port")
    expected = args.events * args.cycles
    batches, checkins = build_batches(args.events, args.batch, args.complete)
    results = {binary: [] for binary in args.binaries}
    for trial in range(args.trials):
        for binary in (args.binaries[::-1] if trial % 2 else args.binaries):
            row = measure(
                binary, args.port, batches, args.window, args.complete, args.cycles, checkins
            )
            print(binary, trial + 1, json.dumps(row), flush=True)
            if row["expired"] != expected or row["completed"] != expected * args.complete:
                raise RuntimeError("unexpected event counts")
            results[binary].append(row)
    for binary, rows in results.items():
        print(binary, "median", json.dumps({
            key: statistics.median(row[key] for row in rows) for key in rows[0]
        }))


if __name__ == "__main__":
    main()
