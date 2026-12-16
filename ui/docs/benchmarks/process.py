"""Check and summarize HTTP recorder results for three dashboard views."""

import argparse
import csv
from pathlib import Path
from statistics import median
import sys

ORDER = ("summary process full", "process full summary", "full summary process",
         "full process summary", "process summary full", "summary full process") * 2
RANGES = ("5m", "15m", "1h")
UNITS = ("ns/op", "bodyB/op", "B/op", "allocs/op")
COLUMNS = ("round", "view", "range", "requests", *UNITS)


def schedule():
    for n, triplet in enumerate(ORDER, 1):
        for view in triplet.split():
            for span in RANGES:
                yield str(n), view, span


def collect(directory):
    for n, view, span in schedule():
        path = directory / f"{n}-{view}.log"
        lines = path.read_text().splitlines()
        timings = [line.split() for line in lines if line.startswith("Benchmark")]
        if not lines or lines[-1] != "PASS" or len(timings) != len(RANGES):
            raise ValueError(f"incomplete test in {path}")
        name, count, *cells = timings[RANGES.index(span)]
        if name != f"BenchmarkConnection/{view}/{span}" or tuple(cells[1::2]) != UNITS:
            raise ValueError(f"unexpected response in {path}")
        yield (n, view, span, count, *cells[::2])


def check(rows):
    if [tuple(row[:3]) for row in rows] != list(schedule()):
        raise ValueError("missing or out-of-order results")
    sizes = {}
    for n, view, span, count, *cells in rows:
        if count != "600" or len(cells) != 4 or min(map(int, cells)) <= 0:
            raise ValueError(f"invalid readings for {n} {view} {span}")
        size = int(cells[1])
        if sizes.setdefault((view, span), size) != size:
            raise ValueError(f"response length changed for {view} {span}")


def show(rows):
    print(f"{len(rows)} timings, {sum(int(r[3]) for r in rows):,} requests")
    for span in RANGES:
        for view in ORDER[0].split():
            samples = [tuple(map(int, r[4:])) for r in rows if tuple(r[1:3]) == (view, span)]
            time, response, allocated, calls = map(median, zip(*samples))
            print(f"{span:>3} {view:>7} {time/1000:>6.1f} us   {response:>6,.0f} response bytes  "
                  f"{allocated:>8,.0f} allocated bytes   {calls:g} allocation calls")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", type=Path, help="directory of benchmark logs")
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
