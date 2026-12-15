"""Compare the same Loss reports refresh on two dashboard builds."""

import argparse
import csv
from pathlib import Path
from statistics import median
import sys

from views import PAIRS, order

CASES = ("empty", "one", "quiet", "one-in-twelve", "busy", "replace")
UNITS = ("ns/op", "bodyB/op", "lists/op", "B/op", "allocs/op")
COLUMNS = ("pair", "build", "case", "refreshes", *UNITS)
# Body bytes and list fetches per refresh, rounded by the Go benchmark.
BODIES = {"before": [6060, 6226, 89561, 89560, 89560, 89560],
          "after": [6057, 6057, 6059, 6074, 6247, 89560]}
LISTS = {"before": [1] * 6, "after": [0, 0, 0, .08333, 1, 1]}


def schedule():
    for pair in range(1, PAIRS + 1):
        for build in order(pair):
            for case in CASES:
                yield str(pair), build, case


def collect(folder):
    for pair in range(1, PAIRS + 1):
        for build in order(pair):
            path = folder / f"{pair}-{build}.txt"
            lines = path.read_text().splitlines()
            if not lines or lines[-1] != "PASS":
                raise ValueError(f"incomplete benchmark in {path}")
            for line in lines:
                if not line.startswith("Benchmark"):
                    continue
                name, count, *fields = line.split()
                if not name.startswith("BenchmarkReportRefresh/") or tuple(fields[1::2]) != UNITS:
                    raise ValueError(f"unexpected benchmark output in {path}")
                yield (str(pair), build, name.split("/", 1)[1], count, *fields[::2])


def check(rows):
    if [tuple(row[:3]) for row in rows] != list(schedule()):
        raise ValueError("missing, duplicated or out-of-order pair")
    for pair, build, case, count, ns, body, lists, allocated, calls in rows:
        i = CASES.index(case)
        if (count != "1200" or min(map(int, (ns, allocated, calls))) <= 0 or
                int(body) != BODIES[build][i] or float(lists) != LISTS[build][i]):
            raise ValueError(f"unexpected workload for pair {pair}, {build}, {case}")


def show(rows):
    print(f"{len(rows)} timings, {sum(int(r[3]) for r in rows):,} refreshes")
    for case in CASES:
        print(case)
        for unit in ("ns/op", "B/op", "bodyB/op", "allocs/op"):
            left, right = [[int(r[COLUMNS.index(unit)]) for r in rows if r[1] == build and r[2] == case]
                           for build in ("before", "after")]
            changes = [100 * (b / a - 1) for a, b in zip(left, right)]
            print(f"  {unit:9} {median(left):9.1f} -> {median(right):9.1f}  {median(changes):+6.2f}%  "
                  f"lower {sum(x < 0 for x in changes):2}/{PAIRS}  "
                  f"before first {median(changes[::2]):+6.2f}%  second {median(changes[1::2]):+6.2f}%")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", type=Path, help="directory with both logs for each pair")
    args = parser.parse_args()
    if args.collect:
        results = list(collect(args.collect))
    else:
        with Path(__file__).with_suffix(".csv").open(newline="") as file:
            reader = csv.reader(file)
            if next(reader, []) != list(COLUMNS):
                raise ValueError("wrong columns")
            results = list(reader)
    check(results)
    if args.collect:
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(results)
    else:
        show(results)
