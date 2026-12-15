"""Check the scrape schedules and compare matching trials. All times below are in µs."""

import argparse
import csv
import math
from pathlib import Path
import re
from statistics import median

from run import LABELS, PERIODS, ROUNDS, SCRAPES, manifest, schedule


BASE = Path(__file__).resolve().parent
HTTP_FIELDS = ("round pipelines period build binary_sha256 scrapes rejections "
               "pipeline_sha256 last_sha256 body_bytes get_cpu_us total_cpu_us "
               "p50_us p95_us warm_KiB end_KiB").split()
RENDER_FIELDS = "pipelines pattern round iterations registry_ns reuse_ns".split()
ITERATIONS = {2: 700, 32: 120, 128: 42}
PATTERNS = ("quiet", "rejected", "one", "half", "each", "all")
TIMES = ("get_cpu_us", "total_cpu_us", "p50_us", "p95_us")


def read(path, fields):
    with path.open(newline="") as stream:
        csv_rows = csv.DictReader(stream)
        if csv_rows.fieldnames != fields:
            raise ValueError(f"wrong columns in {path}")
        rows = list(csv_rows)
    if any(None in row or not all(row.values()) for row in rows):
        raise ValueError(f"malformed row in {path}")
    return rows


def check_http(rows, builds):
    order = [(i, n, period, label) for i in range(1, ROUNDS + 1)
             for n, period, label in schedule(i)]
    if len(rows) != len(order):
        raise ValueError("incomplete HTTP trial set")
    initial, final = {}, {}
    for row, (i, n, period, label) in zip(rows, order):
        count = SCRAPES[n]
        expected = dict(round=i, pipelines=n, period=period, build=label, binary_sha256=builds[label],
                        scrapes=count, rejections=count // period if period else 0)
        if any(row[k] != str(v) for k, v in expected.items()):
            raise ValueError(f"wrong build, order or request count at {i}/{n}/{period}/{label}")
        for values, key, column in [(initial, n, "pipeline_sha256"), (final, (n, period), "last_sha256")]:
            digest = row[column]
            if not re.fullmatch("[0-9a-f]{64}", digest) or values.setdefault(key, digest) != digest:
                raise ValueError(f"unexpected {column} at {i}/{n}/{period}/{label}")
        if (initial[n] == final[n, period]) != (period == 0):
            raise ValueError("the count changed in a quiet trial or failed to change after rejections")
        cpu, total, middle, tail = (float(row[k]) for k in TIMES)
        if (not all(math.isfinite(x) and x > 0 for x in (cpu, total, middle, tail))
                or total < cpu or tail < middle
                or min(int(row[k]) for k in ("body_bytes", "warm_KiB", "end_KiB")) <= 0):
            raise ValueError(f"invalid measurement at {i}/{n}/{period}/{label}")
    if len(set(final.values())) != len(final):
        raise ValueError("different workloads have the same final pipeline block")


def check_render(rows):
    order = [(n, pattern, i) for n in ITERATIONS for pattern in PATTERNS for i in range(1, 9)]
    if len(rows) != len(order):
        raise ValueError("incomplete renderer trial set")
    for row, (n, pattern, i) in zip(rows, order):
        if ([row[k] for k in RENDER_FIELDS[:4]] != [str(n), pattern, str(i), str(ITERATIONS[n])]
                or min(int(row[k]) for k in RENDER_FIELDS[4:]) <= 0):
            raise ValueError(f"invalid renderer trial at {n}/{pattern}/{i}")


def compare(pairs):
    changes = [100 * (new / old - 1) for old, new in pairs]
    return (median(old for old, _ in pairs), median(new for _, new in pairs),
            median(changes), sum(d < 0 for d in changes), median(new - old for old, new in pairs))


def print_comparison(title, pairs):
    before, after, percent, wins, difference = compare(pairs)
    print(f"{title:22} {before:10.2f} {after:10.2f}  {percent:+7.2f}%  "
          f"{wins:2}/{len(pairs):2}  {difference:+10.2f}")


def report(rows, costs):
    index = {(int(r["pipelines"]), int(r["period"]), int(r["round"]), r["build"]): r for r in rows}
    print("Trials, measured GETs, forced rejections:", len(rows), sum(int(r["scrapes"]) for r in rows),
          sum(int(r["rejections"]) for r in rows))
    print("Pipelines/period, metric   control  candidate   paired %   lower  paired diff")
    for n in SCRAPES:
        for period in PERIODS:
            for name in (*TIMES, "warm_KiB", "end_KiB"):
                pairs = [tuple(float(index[n, period, i, label][name]) for label in LABELS)
                         for i in range(1, ROUNDS + 1)]
                print_comparison(f"{n:3}/{period} {name}", pairs)
    print("\nRenderer pairs:", sum(int(r["iterations"]) for r in costs))
    print("Pipelines, pattern        registry      reuse   paired %   lower  paired diff")
    for n in ITERATIONS:
        for pattern in PATTERNS:
            pairs = [tuple(int(r[k]) / ITERATIONS[n] / 1000 for k in RENDER_FIELDS[4:]) for r in costs
                     if int(r["pipelines"]) == n and r["pattern"] == pattern]
            print_comparison(f"{n:3} {pattern}", pairs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--builds", type=Path, default=BASE / "builds.txt")
    parser.add_argument("--http", type=Path, default=BASE / "http.csv")
    parser.add_argument("--render", type=Path, default=BASE / "render.csv")
    args = parser.parse_args()
    http = read(args.http, HTTP_FIELDS)
    render = read(args.render, RENDER_FIELDS)
    check_http(http, manifest(args.builds))
    check_render(render)
    report(http, render)
