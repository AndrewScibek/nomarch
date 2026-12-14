"""Linux release-build comparison using disposable pipelines and loopback HTTP."""

import argparse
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


def sample(pid):
    proc = Path("/proc") / str(pid)
    status = (proc / "status").read_text()
    stat = (proc / "stat").read_text().split()
    return {
        "rss": int(re.search(r"VmRSS:\s+(\d+)", status)[1]),
        "peak": int(re.search(r"VmHWM:\s+(\d+)", status)[1]),
        "cpu": (int(stat[13]) + int(stat[14])) / os.sysconf("SC_CLK_TCK"),
    }


def measure(binary, port, batches, window, complete, cycles):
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
            idle = sample(server.pid)
            latencies = []
            for cycle in range(cycles):
                for body in batches:
                    start = time.perf_counter()
                    conn.request("POST", "/events", body, {"Content-Type": "application/json"})
                    response = conn.getresponse()
                    payload = response.read()
                    if response.status != 200 or json.loads(payload) != {}:
                        raise RuntimeError((response.status, payload))
                    latencies.append((time.perf_counter() - start) * 1000)
                time.sleep(window + 2)
                end = sample(server.pid)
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
            "requests": len(latencies),
            "expired": expired,
            "completed": completed,
            "idle_KiB": idle["rss"],
            "peak_KiB": end["peak"],
            "drained_KiB": end["rss"],
            "cpu_ms": round((end["cpu"] - idle["cpu"]) * 1000),
            "http_p95_ms": round(sorted(latencies)[math.ceil(len(latencies) * 0.95) - 1], 3),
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
    batches = []
    for start in range(0, args.events, args.batch):
        ids = [str(uuid.UUID(int=i)) for i in range(start, min(start + args.batch, args.events))]
        for service in (["a", "b"] if args.complete else ["a"]):
            batches.append(json.dumps({
                "pipeline": "active", "service": service, "events": ids, "meta": {}
            }).encode())
    results = {binary: [] for binary in args.binaries}
    for trial in range(args.trials):
        for binary in (args.binaries[::-1] if trial % 2 else args.binaries):
            row = measure(binary, args.port, batches, args.window, args.complete, args.cycles)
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
