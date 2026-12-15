"""Recompute paired changes in the JSON layout experiments without a server."""

import csv
import math
from pathlib import Path
from statistics import median, quantiles


def read_trials(source):
    with source.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != 18:
        raise ValueError(f"{source} needs eight pairs and two medians")
    labels = ("control", "same" if source.stem == "same-compact" else "candidate")
    pairs = []
    for number in range(1, 9):
        runs = rows[2 * number - 2:2 * number]
        if number % 2 == 0:
            runs.reverse()
        for label, row in zip(labels, runs):
            if (row["binary"] != label or int(row["trial"]) != number
                    or int(row["checkins"]) != 200000 or int(row["shutdown_stderr"])):
                raise ValueError(f"{source} unexpected trial {number}")
            for name, value in row.items():
                if name not in ("binary", "trial", "shutdown_stderr") and (
                        not math.isfinite(float(value)) or float(value) <= 0):
                    raise ValueError(f"{source} invalid reading for {name}")
        pairs.append(runs)
    for i, row in enumerate(rows[-2:]):
        if row["trial"] != "median" or row["binary"] != labels[i]:
            raise ValueError(f"{source} incorrect summary labels")
        for key in row.keys() - {"trial", "binary"}:
            center = median(float(pair[i][key]) for pair in pairs)
            if not math.isclose(center, float(row[key]), rel_tol=0, abs_tol=.00001):
                raise ValueError(f"{source} {labels[i]} summary mismatch for {key}")
    return pairs


def show(directory):
    fields = ("cpu_ns_per_checkin", "accepted_per_s", "p95_ms", "peak_KiB", "drained_KiB")
    requests = processes = observations = 0
    for name in ("pretty", "compact", "meta-last", "spaced", "meta-first", "same-compact"):
        pairs = read_trials(directory / (name + ".csv"))
        processes += 2 * len(pairs)
        observations += sum(int(row["checkins"]) for pair in pairs for row in pair)
        requests += 2 * len(pairs) * 40
        print(name)
        for field in fields:
            a = [float(left[field]) for left, _ in pairs]
            b = [float(right[field]) for _, right in pairs]
            ratios = [100 * (y / x - 1) for x, y in zip(a, b)]
            low, change, high = quantiles(ratios, n=4, method="inclusive")
            print(f"  {field:20} {median(a):10.2f} → {median(b):10.2f}  "
                  f"{change:+6.2f}%  [{low:+6.2f}, {high:+6.2f}]  "
                  f"lower {sum(d < 0 for d in ratios)}/{len(pairs)}  "
                  f"control first {median(ratios[::2]):+.2f}%  "
                  f"second {median(ratios[1::2]):+.2f}%")
    print(f"{processes} processes, {requests:,} requests, {observations:,} check-ins")


if __name__ == "__main__":
    show(Path(__file__).resolve().parent)
