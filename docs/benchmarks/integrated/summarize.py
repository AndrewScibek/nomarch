"""Check the complete experiment and summarize paired medians and order effects."""

import argparse
import csv
import math
from pathlib import Path
import re
from statistics import median, quantiles
import sys

from run import BASE, BUILDS, CASES, COMMON, ROUNDS, build_hashes, sequence


MEASURES = ("accepted_per_s", "p95_ms", "cpu_ns_per_checkin", "writes",
            "idle_KiB", "peak_KiB", "drained_KiB", "processor_ns_per_checkin")
COLUMNS = ["round", "case", "build", *next(iter(CASES.values()))._fields,
           "shutdown_stderr", *MEASURES, "requests_sha256", "binary_sha256"]


def read(path):
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != COLUMNS:
            raise ValueError(f"unexpected columns in {path}")
        return list(reader)


def check(rows, manifest=BASE / "builds.txt"):
    order = [(str(i), case, label) for i in ROUNDS for case, label in sequence(i)]
    if [(r["round"], r["case"], r["build"]) for r in rows] != order:
        raise ValueError("missing, repeated or reordered trials")
    bodies = {}
    binaries = build_hashes(manifest)
    for row in rows:
        case, label = row["case"], row["build"]
        if None in row or any(str(v) != row[k] for k, v in CASES[case]._asdict().items()):
            raise ValueError(f"wrong workload in {row}")
        for k, group, column in ((case, bodies, "requests_sha256"),
                                 ("published" if label == "repeat" else label, binaries, "binary_sha256")):
            digest = row[column]
            if not re.fullmatch("[a-f0-9]{64}", digest or "") or group.setdefault(k, digest) != digest:
                raise ValueError(f"{column} changed for {k}")
        if row["shutdown_stderr"] not in ({"0", "1"} if label == "ancestor" else {"0"}):
            raise ValueError(f"unexpected shutdown diagnostics for {label}")
        for key in MEASURES:
            value = float(row[key])
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"invalid {key}")
        if int(row["peak_KiB"]) < max(int(row["idle_KiB"]), int(row["drained_KiB"])):
            raise ValueError("inconsistent resident memory")
    if len(set(binaries.values())) != len(BUILDS) or len(set(bodies.values())) != len(CASES):
        raise ValueError("expected distinct builds and distinct workloads")


def pairs(rows, case, before, after, field):
    # Insertion order is checked against the actual execution schedule.
    by_round = [{row["build"]: float(row[field]) for row in rows
                 if row["case"] == case and int(row["round"]) == n} for n in ROUNDS]
    left = [r[before] for r in by_round]
    right = [r[after] for r in by_round]
    changes = [100 * (b / a - 1) for a, b in zip(left, right)]
    early, late = [], []
    for row, change in zip(by_round, changes):
        order = list(row)
        (early if order.index(before) < order.index(after) else late).append(change)
    if len(early) != len(late):
        raise ValueError("unbalanced pair order")
    q1, middle, q3 = quantiles(changes, n=4, method="inclusive")
    return (median(left), median(right), middle, q1, q3, sum(x < 0 for x in changes),
            median(early), median(late))


def summarize(rows):
    sums = {name: sum(int(row[name]) for row in rows)
            for name in ("events", "checkins", "posts", "completions", "shutdown_stderr")}
    print(f"{len(rows)} processes, {sums['posts']:,} POSTs, {sums['checkins']:,} check-ins, "
          f"{sums['completions']:,} success reports and {sums['events'] - sums['completions']:,} losses")
    ancestors = sum(r["build"] == "ancestor" for r in rows)
    print(f"Ancestor shutdown diagnostics in {sums['shutdown_stderr']}/{ancestors} processes")
    for case in CASES:
        print(case)
        comparisons = [("ancestor", "candidate")] if case in COMMON else [("published", "repeat")]
        comparisons.extend([("published", "candidate"), ("published", "settings"),
                            ("settings", "candidate")])
        for before, after in comparisons:
            print(f"{before} -> {after}")
            for field in MEASURES:
                a, b, mid, q1, q3, lower, early, late = pairs(rows, case, before, after, field)
                print(f"  {field:26} {a:10.2f} -> {b:10.2f}  {mid:+7.2f}% [{q1:+.2f}, {q3:+.2f}] "
                      f" lower {lower:2}/{len(ROUNDS)}  first {early:+.2f}%  second {late:+.2f}%")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", type=Path, help="combine 1.csv through 12.csv")
    parser.add_argument("--data", type=Path, default=BASE / "trials.csv")
    parser.add_argument("--builds", type=Path, default=BASE / "builds.txt",
                        help="the matching revision and SHA-256 manifest from build-comparison.sh")
    args = parser.parse_args()
    if args.collect:
        records = [r for n in ROUNDS for r in read(args.collect / f"{n}.csv")]
        check(records, args.builds)
        writer = csv.DictWriter(sys.stdout, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    else:
        records = read(args.data)
        check(records, args.builds)
        summarize(records)
