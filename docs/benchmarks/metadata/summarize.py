"""Recalculate paired changes for metadata formatting and HTTP workloads."""

import csv
from itertools import product
import math
from pathlib import Path
from statistics import median, quantiles
import sys

from run import CASES, RECHECK, plan


BASE = Path(__file__).resolve().parent
ROUNDS = range(1, 13)
SIZES = (1, 3, 4, 8, 16, 32, 64, 128, 256, 1000, 5000, 13000)


def read(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def report(label, pairs):
    ratios = [100 * (b / a - 1) for a, b in pairs]
    q1, change, q3 = quantiles(ratios, n=4, method="inclusive")
    print(f"  {label:26} {median(a for a, _ in pairs):10.2f} -> "
          f"{median(b for _, b in pairs):10.2f}  {change:+6.2f}%  "
          f"[{q1:+6.2f}, {q3:+6.2f}]  lower {sum(d < 0 for d in ratios)}/12  "
          f"control first {median(ratios[::2]):+.2f}%  second {median(ratios[1::2]):+.2f}%")


def formatter(path):
    rows = read(path)
    expected = []
    for number in ROUNDS:
        order = ("control", "candidate") if number % 2 else ("candidate", "control")
        sizes = SIZES[number-1:] + SIZES[:number-1]
        expected.extend(product([number], sizes, order))
    if [(int(r["pair"]), int(r["ids"]), r["build"]) for r in rows] != expected:
        raise ValueError("formatter trial order or sizes differ from the benchmark")
    costs = {}
    count = items = 0
    for row in rows:
        size, batches = int(row["ids"]), int(row["batches"])
        if batches != max(100, min(40000, 500000 // size)) or int(row["cpu_ns"]) < 1:
            raise ValueError(f"unexpected batch count or CPU time {row}")
        n = size * batches
        count += batches
        items += n
        costs[int(row["pair"]), size, row["build"]] = int(row["cpu_ns"]) / n
    for a, b in zip(rows[::2], rows[1::2]):
        if a["bytes"] != b["bytes"] or int(a["bytes"]) < int(a["ids"]) * int(a["batches"]) * 38:
            raise ValueError("log byte counts differ or are too short")
    print(f"Logger, CPU ns per UUID, {count:,} batches, {items:,} UUIDs")
    for size in SIZES:
        report(f"{size} IDs", [(costs[i, size, "control"], costs[i, size, "candidate"])
                              for i in ROUNDS])


def servers(rows, workloads=CASES):
    expected = [(i, name, build) for i in ROUNDS for name, order in plan(i, workloads) for build in order]
    if [(int(r["round"]), r["case"], r["binary"]) for r in rows] != expected:
        raise ValueError("server identity, case or run order differs from the plan")
    fields = ("processor_ns_per_checkin", "cpu_ns_per_checkin", "accepted_per_s",
              "p95_ms", "peak_KiB", "drained_KiB")
    runs = {}
    post_count = checkins = completions = meta_count = 0
    for row in rows:
        name = row["case"]
        layout, mode, size, events = workloads[name]
        if (row["layout"] != layout or row["mode"] != mode
                or int(row["batch"]) != size or int(row["events"]) != events
                or int(row["checkins"]) != events * 2 or int(row["shutdown_stderr"])):
            raise ValueError(f"unexpected workload {row}")
        for field in (*fields, "writes", "idle_KiB"):
            value = float(row[field])
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"invalid {field} in {row}")
        runs[name, int(row["round"]), row["binary"]] = row
        requests = 2 * math.ceil(events / size)
        post_count += requests
        if layout.startswith("meta-"):
            meta_count += requests
        checkins += int(row["checkins"])
        completions += events
    print(f"{len(rows)} processes, {post_count:,} requests, {meta_count:,} metadata records, "
          f"{checkins:,} check-ins, {completions:,} completions")
    for name in workloads:
        print(name)
        target = "same" if name == "same" else "candidate"
        for field in fields:
            report(field, [(float(runs[name, i, "control"][field]), float(runs[name, i, target][field]))
                           for i in ROUNDS])


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--collect":
        rows = [r for n in ROUNDS for r in read(Path(sys.argv[2]) / f"{n}.csv")]
        writer = csv.DictWriter(sys.stdout, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    else:
        formatter(BASE / "formatter.csv")
        servers(read(BASE / "http.csv"))
        if (BASE / "recheck.csv").exists():
            print("Follow-up with matched layouts, changed ordering and one CPU")
            servers(read(BASE / "recheck.csv"), RECHECK)
