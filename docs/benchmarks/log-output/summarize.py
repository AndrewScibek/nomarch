"""Validate the logging experiment and report within-round differences."""

import argparse
import csv
from pathlib import Path
import re
from statistics import median, quantiles
import sys

from run import WORKLOADS, TREATMENTS, ROUNDS, plan, validate


BASE = Path(__file__).resolve().parent
FIELDS = ("processor_ns_per_checkin", "cpu_ns_per_checkin", "accepted_per_s",
          "p95_ms", "peak_KiB", "drained_KiB")


def read(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def inspect(rows):
    expected = [(n, case, treatment) for n in ROUNDS for case, treatment in plan(n)]
    if [(int(r["round"]), r["case"], r["treatment"]) for r in rows] != expected:
        raise ValueError("missing, repeated or reordered trial")
    digests = {r["sha256"] for r in rows}
    if len(digests) != 1 or not re.fullmatch("[0-9a-f]{64}", digests.pop()):
        raise ValueError("missing or inconsistent binary digest")
    for (_, case, treatment), row in zip(expected, rows):
        validate(case, treatment, row)


def pair_stats(pairs):
    ratios = [(b / a - 1) * 100 for a, b in pairs]
    low, middle, high = quantiles(ratios, n=4, method="inclusive")
    return (median(a for a, _ in pairs), median(b for _, b in pairs), middle,
            low, high, sum(r < 0 for r in ratios))


def post_count(row):
    # A and B each have their own final partial batch.
    events, batch = int(row["events"]), int(row["batch"])
    return ((events + batch - 1) // batch) * (1 if row["mode"] == "missing" else 2)


def report(rows):
    runs = {(r["case"], r["treatment"], int(r["round"])): r for r in rows}
    checkins = posts = completions = losses = 0
    for row in rows:
        n = int(row["checkins"])
        checkins += n
        posts += post_count(row)
        if row["mode"] == "missing":
            losses += n
        else:
            completions += int(row["events"])
    print(f"{len(rows)} processes, {posts:,} POSTs, {checkins:,} check-ins, "
          f"{completions:,} completed IDs and {losses:,} loss reports")
    for case in WORKLOADS:
        print(case)
        for treatment in TREATMENTS:
            first = runs[case, treatment, 1]
            reports, tags = map(int, (first["report_bytes"], first["metadata_bytes"]))
            print(f"  {treatment:12} {reports:>10,} report bytes, {tags:>10,} metadata bytes")
        contrasts = [("all", t) for t in TREATMENTS[1:]]
        for control, treatment in contrasts + [("losses", "omit"), ("repeat", "losses")]:
            print(f"{control} -> {treatment}")
            for field in FIELDS:
                pairs = [(float(runs[case, control, n][field]), float(runs[case, treatment, n][field]))
                         for n in ROUNDS]
                a, b, middle, low, high, count = pair_stats(pairs)
                early = [100 * (y / x - 1) for i, (x, y) in zip(ROUNDS, pairs)
                         if list(plan(i)).index((case, control)) < list(plan(i)).index((case, treatment))]
                if len(early) != len(ROUNDS) // 2:
                    raise ValueError("run order is unbalanced")
                print(f"  {field:26} {a:10.2f} -> {b:10.2f}  {middle:+6.2f}%  "
                      f"[{low:+6.2f}, {high:+6.2f}]  lower {count}/12  first {median(early):+.2f}%")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", type=Path, help="folder with 1.csv through 12.csv")
    args = parser.parse_args()
    if args.collect:
        rows = [r for n in ROUNDS for r in read(args.collect / f"{n}.csv")]
        inspect(rows)
        writer = csv.DictWriter(sys.stdout, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    else:
        rows = read(BASE / "trials.csv")
        inspect(rows)
        report(rows)
