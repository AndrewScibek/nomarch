"""Validate raw profile files and show the change within each pair."""

import argparse
import csv
from pathlib import Path
from statistics import median
import sys

from measure import FIELDS, INPUTS, POSTS, ROUNDS, SCENARIOS, TOOLS, bodies, manifest, plan

HERE = Path(__file__).resolve().parent
MEASURES = {"memcheck": ("allocations", "frees", "allocated_bytes"), "cachegrind": ("instructions",)}


def read(path):
    with path.open(newline="") as src:
        rows = csv.DictReader(src)
        if tuple(rows.fieldnames or ()) != FIELDS:
            raise ValueError(f"wrong columns in {path}")
        return list(rows)


def check(rows, hashes):
    sequence = [(str(n), tool, *job) for n in ROUNDS for tool in TOOLS for job in plan(n, tool)]
    if [tuple(row[f] for f in FIELDS[:5]) for row in rows] != sequence:
        raise ValueError("missing, repeated or reordered trials")
    lengths = {case: len(next(bodies(case))) for case in INPUTS}
    for row in rows:
        case, tool, build = row["case"], row["tool"], row["build"]
        if (None in row or row["sha256"] != hashes[build] or int(row["posts"]) != POSTS
                or int(row["checkins"]) != INPUTS[case][0] * POSTS or int(row["body_bytes"]) != lengths[case]):
            raise ValueError("invalid request counts or binary digest")
        for key in FIELDS[8:-1]:
            if key in MEASURES[tool]:
                if int(row[key]) <= 0:
                    raise ValueError(f"invalid {key}")
            elif row[key] != "":
                raise ValueError(f"unexpected {key}")
        if tool == "memcheck" and int(row["frees"]) > int(row["allocations"]):
            raise ValueError("inconsistent allocation totals")


def compare(index, policy, case, tool, key):
    def sample(build, n):
        return int(index[n, tool, policy, case, build][key])
    control = [sample("control", n) for n in ROUNDS]
    candidate = [sample("candidate", n) for n in ROUNDS]
    ratios = [100 * (b / a - 1) for a, b in zip(control, candidate)]
    return (median(control), median(candidate), median(ratios), min(ratios), max(ratios),
            sum(x < 0 for x in ratios))


def report(rows):
    index = {(int(r["round"]), r["tool"], r["policy"], r["case"], r["build"]): r for r in rows}
    posts = sum(int(r["posts"]) for r in rows)
    checkins = sum(int(r["checkins"]) for r in rows)
    print(f"{len(rows)} processes, {posts:,} POSTs and {checkins:,} UUID observations")
    for policy, case in SCENARIOS:
        print(policy, case)
        for tool, fields in MEASURES.items():
            for field in fields:
                if field == "frees":
                    continue
                a, b, mid, low, high, lower = compare(index, policy, case, tool, field)
                print(f"  {field:16} {a:13,.1f} -> {b:13,.1f}  {mid:+.2f}% "
                      f"[{low:+.2f}%, {high:+.2f}%]  lower {lower}/{len(ROUNDS)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--builds", type=Path, default=HERE / "builds.txt")
    parser.add_argument("--collect", type=Path, help="folder containing the run files")
    parser.add_argument("--data", type=Path, default=HERE / "trials.csv")
    args = parser.parse_args()
    if args.collect:
        rows = [row for n in ROUNDS for tool in TOOLS
                for row in read(args.collect / f"{tool}-{n}.csv")]
    else:
        rows = read(args.data)
    check(rows, manifest(args.builds))
    if args.collect:
        out = csv.DictWriter(sys.stdout, fieldnames=FIELDS, lineterminator="\n")
        out.writeheader()
        out.writerows(rows)
    else:
        report(rows)
