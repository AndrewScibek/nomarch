"""Validate the same inputs for both collectors and compare paired timings."""

import argparse
import csv
from pathlib import Path
from statistics import median
import sys

from views import PAIRS, order

# Pipeline count -> (reads per timing, metrics response bytes).
SIZES = {2: (1200, 6335), 32: (100, 67955), 128: (30, 265139)}
CASES = ("idle", "occasional", "changing")
UNITS = ("ns/op", "scrape-B", "B/op", "allocs/op")
FIELDS = ("pair", "build", "pipelines", "case", "reads", *UNITS)


def groups():
    for pair in range(1, PAIRS + 1):
        for build in order(pair):
            for size in SIZES:
                yield str(pair), build, str(size)


def collect(directory):
    for pair, build, size in groups():
        source = directory / f"{pair}-{build}-{size}.txt"
        lines = source.read_text().splitlines()
        if not lines or lines[-1] != "PASS":
            raise ValueError(f"incomplete benchmark {source}")
        results = [line.split() for line in lines if line.startswith("Benchmark")]
        if len(results) != len(CASES):
            raise ValueError(f"wrong case count in {source}")
        for case, (name, reads, *cells) in zip(CASES, results):
            if (name != f"BenchmarkCollectorRead/{size}/{case}"
                    or len(cells) != 2 * len(UNITS) or tuple(cells[1::2]) != UNITS):
                raise ValueError(f"unexpected benchmark in {source}")
            yield (pair, build, size, case, reads, *cells[::2])


def validate(rows):
    if [tuple(row[:4]) for row in rows] != [(*g, case) for g in groups() for case in CASES]:
        raise ValueError("missing, extra or out-of-order timings")
    for row in rows:
        if len(row) != len(FIELDS) or min(map(int, row[4:])) <= 0:
            raise ValueError(f"bad measurement {row}")
        if (int(row[4]), int(row[6])) != SIZES[int(row[2])]:
            raise ValueError(f"changed workload {row}")


def show(rows):
    index = {tuple(r[:4]): dict(zip(FIELDS, r)) for r in rows}
    print(f"{len(rows)} timings, {sum(int(r[4]) for r in rows):,} collector reads")
    for size, (reads, length) in SIZES.items():
        for case in CASES:
            print(f"{size} pipelines, {case}, {length:,} bytes, {reads} reads per timing")
            for unit in ("ns/op", "B/op", "allocs/op"):
                before, after = [[int(index[str(n), name, str(size), case][unit])
                                  for n in range(1, PAIRS + 1)] for name in ("before", "after")]
                changes = [100 * (b / a - 1) for a, b in zip(before, after)]
                print(f"  {unit:9} {median(before):12,.1f} -> {median(after):12,.1f}  "
                      f"{median(changes):+6.2f}%  lower {sum(x < 0 for x in changes):2}/{PAIRS}  "
                      f"before first {median(changes[::2]):+6.2f}%  second {median(changes[1::2]):+6.2f}%")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--collect", type=Path, help="folder containing the paired Go outputs")
    source.add_argument("csv", type=Path, nargs="?", default=Path(__file__).with_suffix(".csv"))
    args = parser.parse_args()
    if args.collect:
        data = list(collect(args.collect))
        validate(data)
        out = csv.writer(sys.stdout, lineterminator="\n")
        out.writerow(FIELDS)
        out.writerows(data)
    else:
        with args.csv.open(newline="") as stream:
            reader = csv.reader(stream)
            if tuple(next(reader, [])) != FIELDS:
                raise ValueError("unexpected measurement columns")
            data = list(reader)
        validate(data)
        show(data)
