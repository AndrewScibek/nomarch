"""Check the eight trial pairs per CSV and summarize paired changes."""

import csv
from pathlib import Path
from statistics import median, quantiles


def pairs(source):
    with source.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    labels = ("control", "same" if source.stem.startswith("same-") else "candidate")
    if len(rows) != 18 or [r["trial"] for r in rows[-2:]] != ["median", "median"]:
        raise ValueError(f"{source} needs 16 runs and two summaries")
    result = []
    for number in range(8):
        pair = rows[2 * number:2 * number + 2]
        if number % 2:
            pair.reverse()
        if (tuple(row["binary"] for row in pair) != labels
                or any(int(row["trial"]) != number + 1 or int(row["shutdown_stderr"]) for row in pair)
                or pair[0]["checkins"] != pair[1]["checkins"]):
            raise ValueError(f"{source} unexpected trial {number + 1}")
        result.append(pair)
    for index, row in enumerate(rows[-2:]):
        for field in row.keys() - {"binary", "trial"}:
            expected = median(float(pair[index][field]) for pair in result)
            if row["binary"] != labels[index] or abs(float(row[field]) - expected) > 0.00001:
                raise ValueError(f"{source} inconsistent summary for {labels[index]} {field}")
    return result


def show(directory):
    processes = observations = 0
    for source in sorted(directory.glob("*.csv")):
        trials = pairs(source)
        processes += 2 * len(trials)
        observations += sum(int(row["checkins"]) for pair in trials for row in pair)
        print(source.name)
        for field in ("cpu_ns_per_checkin", "accepted_per_s", "p95_ms", "peak_KiB", "drained_KiB"):
            first = [float(a[field]) for a, _ in trials]
            second = [float(b[field]) for _, b in trials]
            changes = [100 * (b / a - 1) for a, b in zip(first, second)]
            low, mid, high = quantiles(changes, n=4, method="inclusive")
            direction = 1 if field == "accepted_per_s" else -1
            better = sum(direction * value > 0 for value in changes)
            print(f"  {field:20} {median(first):10.2f} → {median(second):10.2f}  "
                  f"{mid:+6.2f}%  [{low:+5.1f}, {high:+5.1f}]  {better}/{len(trials)} better")
    print(f"{processes:,} trials, {observations:,} check-ins")


if __name__ == "__main__":
    show(Path(__file__).resolve().parent)
