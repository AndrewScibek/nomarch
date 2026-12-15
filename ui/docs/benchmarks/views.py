"""Check paired dashboard runs and summarize time, allocation and body size."""

import csv
from pathlib import Path
from statistics import median
import sys


QUERIES = [prefix + suffix
           for prefix in ("range=5m", "range=15m", "range=1h", "range=1h&pipeline=github-checks")
           for suffix in ("", "&view=summary")]
PAIRS = 12
KEYS = ("ns/op", "bodyB/op", "B/op", "allocs/op")


def collect(folder):
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["pair", "build", "query", "requests", *KEYS])
    for number in range(1, PAIRS + 1):
        for name in order(number):
            source = folder / f"{number}-{name}.txt"
            lines = source.read_text().splitlines()
            if "PASS" not in lines:
                raise ValueError(f"{source} did not pass")
            for line in lines:
                if not line.startswith("BenchmarkDashboardViews/"):
                    continue
                case, count, *values = line.split()
                metrics = dict(zip(values[1::2], values[::2]))
                writer.writerow([number, name, case.split("/", 1)[1], count,
                                 *(metrics[key] for key in KEYS)])


def order(number):
    return ("before", "after") if number % 2 else ("after", "before")


def show(source):
    with source.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    expected = [(str(i), side, query)
                for i in range(1, PAIRS + 1) for side in order(i) for query in QUERIES]
    if [(r["pair"], r["build"], r["query"]) for r in rows] != expected:
        raise ValueError("missing, extra or out-of-order cases")
    runs = {}
    for row in rows:
        if row["requests"] != "400" or min(int(row[k]) for k in KEYS) < 1:
            raise ValueError(f"invalid measurement {row!r}")
        runs[int(row["pair"]), row["build"], row["query"]] = row
    for query in QUERIES:
        print(query)
        for field in KEYS:
            before, after = [[int(runs[i, side, query][field]) for i in range(1, PAIRS + 1)]
                             for side in ("before", "after")]
            ratio = [100 * (b / a - 1) for a, b in zip(before, after)]
            print(f"  {field:10} {median(before):9.1f} -> {median(after):9.1f}  "
                  f"{median(ratio):+6.2f}%  lower {sum(d < 0 for d in ratio)}/{PAIRS}  "
                  f"before first {median(ratio[::2]):+6.2f}%  second {median(ratio[1::2]):+6.2f}%")
    print(f"{len(rows)} measurements, {sum(int(r['requests']) for r in rows):,} handler calls")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--collect":
        collect(Path(sys.argv[2]))
    else:
        show(Path(sys.argv[1]) if len(sys.argv) == 2 else Path(__file__).with_name("views.csv"))
