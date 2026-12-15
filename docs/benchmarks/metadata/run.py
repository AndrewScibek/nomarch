"""Run one interleaved round against local Nomarch release binaries on Linux."""

import argparse
import csv
from pathlib import Path
import random
import subprocess
import sys


CASES = {
    # Label, JSON layout, check-in order, IDs per batch and distinct IDs.
    "bulk": ("meta-last", "complete", 5000, 250000),
    "shuffled": ("meta-first", "shuffled", 5000, 250000),
    "medium": ("meta-first", "complete", 128, 32768),
    "single": ("meta-last", "complete", 1, 256),
    "plain": ("compact", "complete", 5000, 250000),
    "same": ("meta-last", "complete", 5000, 250000),
}


def plan(number):
    cases = list(CASES)
    random.Random(48 + number).shuffle(cases)
    for label in cases:
        pair = ["control", "same" if label == "same" else "candidate"]
        if number % 2 == 0:
            pair.reverse()
        yield label, pair


def run(args):
    if not Path("control").samefile("same") or Path("candidate").samefile("control"):
        raise RuntimeError("same must resolve to control, candidate must be separate")
    writer = None
    for label, pair in plan(args.round):
        layout, mode, batch, events = CASES[label]
        command = [
            sys.executable, "-B", str(args.runner), "--server-cpus", args.server_cpus,
            "--processor-cpu", "--mode", mode, "--layout", layout, "--batch", str(batch),
            "--events", str(events), "--window", "2", "--trials", "1", *pair,
        ]
        output = subprocess.check_output(command, text=True)
        rows = list(csv.DictReader(output.splitlines()))
        if (len(rows) != 4 or [r["binary"] for r in rows] != pair * 2
                or [r["trial"] for r in rows] != ["1", "1", "median", "median"]):
            raise RuntimeError(f"invalid output for {label}")
        for row, summary in zip(rows[:2], rows[2:]):
            if int(row["checkins"]) != 2 * events or int(row["shutdown_stderr"]):
                raise RuntimeError(f"invalid trial for {label}")
            del row["trial"]
            if any(float(summary[k]) != float(v) for k, v in row.items() if k != "binary"):
                raise RuntimeError(f"summary mismatch for {label}")
            reading = dict(round=args.round, case=label, layout=layout, mode=mode,
                           batch=batch, events=events, **row)
            if writer is None:
                writer = csv.DictWriter(sys.stdout, reading, lineterminator="\n")
                writer.writeheader()
            writer.writerow(reading)
        sys.stdout.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("round", type=int, choices=range(1, 13))
    parser.add_argument("--server-cpus", required=True)
    parser.add_argument("--runner", type=Path,
                        default=Path(__file__).resolve().parents[3] / "scripts" / "compare.py")
    run(parser.parse_args())
