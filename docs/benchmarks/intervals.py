"""Collect paired history timings. Check workload sizes before comparing builds."""

import csv
from pathlib import Path
from statistics import median
import sys

from views import PAIRS, QUERIES, order


SCENARIOS = [name + view for name in ("scrape", "reset", "refusals")
             for view in ("", "&view=summary")]
CASES = ["record", *SCENARIOS, *QUERIES]
COLUMNS = ["pair", "build", "case", "operations", "ns/op", "B/op", "allocs/op",
           "bodyB/op", "samples/op"]


def cases():
    for pair in range(1, PAIRS + 1):
        for build in order(pair):
            for case in CASES:
                yield str(pair), build, case


def collect(folder):
    writer = csv.DictWriter(sys.stdout, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    for pair in range(1, PAIRS + 1):
        for build in order(pair):
            path = folder / f"{pair}-{build}.txt"
            lines = path.read_text().splitlines()
            if "PASS" not in lines:
                raise ValueError(f"incomplete run in {path}")
            found = {}
            for line in lines:
                if not line.startswith("Benchmark"):
                    continue
                title, operations, *fields = line.split()
                if title == "BenchmarkHistoryRecord":
                    case = "record"
                elif title.startswith(("BenchmarkDashboardViews/", "BenchmarkDashboardInterruptions/")):
                    case = title.split("/", 1)[1]
                else:
                    raise ValueError(f"unexpected benchmark {title}")
                metrics = dict(zip(fields[1::2], fields[::2]))
                if case in found or len(fields) != 8 or len(metrics) != 4:
                    raise ValueError(f"duplicate or malformed result in {path}")
                if "samples/op" in metrics:
                    if float(metrics["samples/op"]) != 722:
                        raise ValueError(f"unexpected sample count in {path}")
                    metrics["samples/op"] = 722
                found[case] = dict(pair=pair, build=build, case=case, operations=operations, **metrics)
            if set(found) != set(CASES):
                raise ValueError(f"unexpected or missing cases in {path}")
            writer.writerows(found[c] for c in CASES)


def show(path):
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != COLUMNS:
            raise ValueError("unexpected columns")
        rows = list(reader)
    keys = list(cases())
    if [(r["pair"], r["build"], r["case"]) for r in rows] != keys:
        raise ValueError("missing, extra or out-of-order timings")
    runs = dict(zip(keys, rows))
    for name in CASES:
        before, after = [[runs[str(i), build, name] for i in range(1, PAIRS + 1)]
                         for build in ("before", "after")]
        for row in before + after:
            if (None in row or row["operations"] != "400"
                    or min(int(row[k]) for k in ("ns/op", "B/op", "allocs/op")) < 1):
                raise ValueError(f"bad measurement {row}")
            if name == "record":
                if row["samples/op"] != "722" or row["bodyB/op"]:
                    raise ValueError("incorrect collector workload")
            elif row["samples/op"] or int(row["bodyB/op"]) <= 0 or row["bodyB/op"] != before[0]["bodyB/op"]:
                raise ValueError(f"body length changed for {name}")
        print(name, before[0]["bodyB/op"] or "722 samples")
        for unit in ("ns/op", "B/op", "allocs/op"):
            left, right = [[int(row[unit]) for row in group] for group in (before, after)]
            ratios = [100 * (b / a - 1) for a, b in zip(left, right)]
            print(f"  {unit:9} {median(left):9.1f} -> {median(right):9.1f}  {median(ratios):+6.2f}%  "
                  f"lower {sum(x < 0 for x in ratios):2}/{PAIRS}  "
                  f"before first {median(ratios[::2]):+6.2f}%  second {median(ratios[1::2]):+6.2f}%")
    writes = sum(int(row["operations"]) * int(row["samples/op"] or 0) for row in rows)
    handlers = sum(int(row["operations"]) for row in rows if row["bodyB/op"])
    print(f"{len(rows)} timings, {handlers:,} handler calls and {writes:,} sample insertions")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--collect":
        collect(Path(sys.argv[2]))
    else:
        show(Path(sys.argv[1]) if len(sys.argv) == 2 else Path(__file__).with_suffix(".csv"))
