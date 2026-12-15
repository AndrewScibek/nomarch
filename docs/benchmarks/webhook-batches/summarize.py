"""Check the seven webhook cases per round and compare each with one ID per POST."""

import argparse
import csv
import math
from pathlib import Path
from statistics import median, quantiles


CASES = {"burst": {1: 12288, 8: 1536, 64: 192, 512: 24},
         "steady": {1: 1536, 4: 384, 64: 309}}


def load(path):
    data = {}
    with path.open(newline="") as source:
        for row in csv.DictReader(source):
            profile = row.pop("profile")
            trial, limit = int(row["trial"]), int(row["max_ids"])
            key = profile, limit, trial
            counts = CASES[profile]
            order = list(counts) if trial % 2 else list(reversed(counts))
            if (key in data or int(row["position"]) != order.index(limit) + 1
                    or int(row["requests"]) != counts[limit]
                    or int(row["alerts"]) * 3 != counts[1]
                    or int(row["observations"]) != counts[1] or int(row["max_wait_ms"]) != 10):
                raise ValueError(f"Unexpected trial {key}")
            numbers = {name: float(value) for name, value in row.items()}
            if not all(math.isfinite(value) and value > 0 for value in numbers.values()):
                raise ValueError(f"Invalid reading in {key}")
            if numbers["ready_to_ack_p95_ms"] > numbers["wall_ns"] / 1e6:
                raise ValueError(f"Delay exceeds wall time in {key}")
            data[key] = numbers
    rounds = sorted({trial for _, _, trial in data})
    expected = {(profile, limit, trial) for profile, counts in CASES.items()
                for limit in counts for trial in rounds}
    if (not rounds or rounds != list(range(1, len(rounds) + 1)) or expected != data.keys()):
        raise ValueError("Expected consecutive rounds of seven complete cases")
    return data, rounds


def summarize(path):
    data, rounds = load(path)
    print(f"{len(rounds)} rounds, {len(data)} processes")
    print("profile  max  requests   bytes  CPU_ms  paired CPU change [middle 50%]   wall_ms  HTTP_p95_ms  ready_p95_ms")
    for profile, counts in CASES.items():
        for limit, requests in counts.items():
            rows = [data[profile, limit, trial] for trial in rounds]
            changes = [100 * (row["server_cpu_ns"] / data[profile, 1, trial]["server_cpu_ns"] - 1)
                       for trial, row in zip(rounds, rows)]
            q1, _, q3 = quantiles(changes, n=4, method="inclusive") if len(changes) > 1 else changes * 3

            def mid(name):
                return median(row[name] for row in rows)

            print(f"{profile:6} {limit:5} {requests:7} {mid('body_bytes'):9.0f} "
                  f"{mid('server_cpu_ns') / 1e6:7.2f}   {median(changes):+7.2f}% [{q1:+7.2f}, {q3:+7.2f}]  "
                  f"{mid('wall_ns') / 1e6:10.2f} {mid('request_p95_ms'):12.3f} "
                  f"{mid('ready_to_ack_p95_ms'):13.2f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", nargs="?", type=Path, default=Path(__file__).with_name("trials.csv"))
    summarize(parser.parse_args().csv)
