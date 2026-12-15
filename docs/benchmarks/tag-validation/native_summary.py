"""Check the HTTP traces, then compare each server with both control runs."""

import argparse
import csv
from pathlib import Path
from statistics import median
import sys

from native import (FIELDS, INPUTS, NATIVE_ROUNDS, SCENARIOS, batch_output, fingerprint,
                    manifest, order, post_count, requests_for)

HERE = Path(__file__).resolve().parent


def read(path):
    with path.open(newline="") as file:
        rows = csv.DictReader(file)
        if tuple(rows.fieldnames or ()) != FIELDS:
            raise ValueError(f"wrong headers in {path}")
        return list(rows)


def expected_work(policy, case):
    bodies = tuple(requests_for(policy, case))
    posts = post_count(policy, case)
    count = INPUTS[case][0] * posts
    if len(bodies) != posts or count > 100000 or len({len(b) for b in bodies}) != 1:
        raise ValueError("incorrect request sequence")
    lines = posts if policy == "on" and INPUTS[case][1] else 0
    raw = sum(len(payload) for payload in batch_output(bodies, policy, case))
    return posts, count, len(bodies[0]), fingerprint(bodies), lines, raw


def check(rows, hashes, rounds=NATIVE_ROUNDS):
    planned = [(str(n), *run) for n in rounds for run in order(n)]
    if [tuple(row[f] for f in FIELDS[:4]) for row in rows] != planned:
        raise ValueError("wrong build order or missing trials")
    expected = {job: expected_work(*job) for job in SCENARIOS}
    output_lengths = {}
    for row in rows:
        job = row["policy"], row["case"]
        build = "control" if row["build"] == "repeat" else row["build"]
        if None in row or None in row.values() or row["sha256"] != hashes[build]:
            raise ValueError(f"wrong columns or executable for {job}")
        cols = [int(row[name]) for name in FIELDS[4:-2]]
        posts, checkins, length, elapsed, cpu, p50, p95, p99, records, size = cols
        expected_bytes = expected[job][-1]
        if (posts, checkins, length, row["requests_sha256"], records) != expected[job][:-1]:
            raise ValueError(f"unexpected requests for {job}")
        if not (cpu > 0 and 0 < p50 <= p95 <= p99 <= elapsed):
            raise ValueError(f"unexpected time for {job}")
        if (records and size <= expected_bytes or not records and size
                or output_lengths.setdefault(job, size) != size):
            raise ValueError(f"inconsistent batch output for {job}")


def compare(rows):
    requests = sum(int(row["posts"]) for row in rows)
    checkins = sum(int(row["checkins"]) for row in rows)
    body_bytes = sum(int(row["posts"]) * int(row["body_bytes"]) for row in rows)
    print(f"{len(rows)} processes, {requests:,} requests, {checkins:,} check-ins, "
          f"{body_bytes:,} request bytes")
    indices = {}
    for row in rows:
        posts = int(row["posts"])
        indices[int(row["round"]), row["policy"], row["case"], row["build"]] = {
            "CPU us/POST": int(row["cpu_ns"]) / posts / 1000,
            "POST/s": posts * 1e9 / int(row["send_ns"]),
            "p95 us": int(row["p95_ns"]) / 1000,
        }
    for policy, case in SCENARIOS:
        print(policy, case)
        for metric in ("CPU us/POST", "POST/s", "p95 us"):
            values = {build: [indices[n, policy, case, build][metric] for n in NATIVE_ROUNDS]
                      for build in ("control", "candidate", "repeat")}
            print(f"  {metric:11} "
                  + "  ".join(f"{k} {median(v):,.2f}" for k, v in values.items()))
            for base, other in (("control", "candidate"), ("repeat", "candidate"),
                                ("control", "repeat")):
                changes = [100 * (b / a - 1) for a, b in zip(values[base], values[other])]
                print(f"    {other} vs {base} {median(changes):+.2f}% "
                      f"[{min(changes):+.2f}%, {max(changes):+.2f}%]  "
                      f"lower {sum(c < 0 for c in changes)}/{len(changes)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--builds", type=Path, default=HERE / "builds.txt")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--collect", type=Path, help="directory with one CSV per round")
    inputs.add_argument("--data", type=Path, default=HERE / "native.csv")
    args = parser.parse_args()
    if args.collect:
        data = [row for n in NATIVE_ROUNDS for row in read(args.collect / f"{n}.csv")]
    else:
        data = read(args.data)
    check(data, manifest(args.builds))
    if args.collect:
        out = csv.DictWriter(sys.stdout, fieldnames=FIELDS, lineterminator="\n")
        out.writeheader()
        out.writerows(data)
    else:
        compare(data)
