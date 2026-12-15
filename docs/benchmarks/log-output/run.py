"""Compare optional logs on one release, including retained reports and bytes."""

import argparse
import csv
import hashlib
import math
from pathlib import Path
import random
import subprocess
import sys


WORKLOADS = {
    # Arrival order, distinct UUIDs, UUIDs in each HTTP request.
    "ordered": ("complete", 250000, 5000),
    "shuffled": ("shuffled", 250000, 5000),
    "medium": ("complete", 32768, 128),
    "single": ("complete", 256, 1),
    "missing": ("missing", 100000, 2500),
}
# Names of the four --logging policies, a sender that omits unused tags,
# and a second copy of the first treatment to show within-round noise.
TREATMENTS = ("all", "completions", "metadata", "losses", "omit", "repeat")
ROUNDS = range(1, 13)


def plan(number):
    cases = list(WORKLOADS)
    random.Random(170 + number).shuffle(cases)
    for case in cases:
        # Six rotations give every treatment one turn in each position
        # and every ordered pair of adjacent treatments once. Reverse
        # the order during the second pass to balance earlier/later runs.
        sequence = (0, 1, 5, 2, 4, 3)
        if number > 6:
            sequence = sequence[::-1]
        offset = number - 1 + list(WORKLOADS).index(case)
        for index in sequence:
            yield case, TREATMENTS[(offset + index) % len(TREATMENTS)]


def parameters(case, treatment):
    mode, events, batch = WORKLOADS[case]
    policy = {"repeat": "all", "omit": "losses"}.get(treatment, treatment)
    layout = "compact" if treatment == "omit" else "meta-last"
    return dict(mode=mode, events=events, batch=batch, logging=policy, layout=layout)


def validate(case, treatment, row):
    params = parameters(case, treatment)
    if any(str(row[k]) != str(v) for k, v in params.items()):
        raise ValueError(f"wrong workload {row}")
    events = params["events"]
    missing = params["mode"] == "missing"
    checkins = events if missing else 2 * events
    posts = math.ceil(events / params["batch"]) * (1 if missing else 2)
    successes = params["logging"] in ("all", "completions")
    tags = params["logging"] in ("all", "metadata")
    # Exact line lengths for these service names, this tag and this build.
    # compare.py independently reads the IDs, checks masks and matches tags.
    reports = (180 if missing else 159 if successes else 0) * events
    metadata = (38 * checkins + 93 * posts) if tags else 0
    if (int(row["checkins"]) != checkins or int(row["shutdown_stderr"]) != 0
            or int(row["report_bytes"]) != reports or int(row["metadata_bytes"]) != metadata):
        raise ValueError(f"wrong totals {row}")
    for field in ("cpu_ns_per_checkin", "processor_ns_per_checkin", "p95_ms", "accepted_per_s",
                  "writes", "peak_KiB", "idle_KiB", "drained_KiB"):
        if not math.isfinite(float(row[field])) or float(row[field]) <= 0:
            raise ValueError(f"invalid {field} in {row}")


def once(options, case, treatment):
    params = parameters(case, treatment)
    command = [
        sys.executable, "-B", str(options.runner), "--trials", "1", "--processor-cpu",
        "--window", "2", "--server-cpus", options.server_cpus,
    ]
    for k, v in params.items():
        command.extend(("--" + k, str(v)))
    command.append(str(options.binary))
    result = subprocess.check_output(command, text=True)
    rows = list(csv.DictReader(result.splitlines()))
    if (len(rows) != 2 or [r.pop("trial") for r in rows] != ["1", "median"]
            or any(r.pop("binary") != str(options.binary) for r in rows)
            or any(float(rows[0][k]) != float(rows[1][k]) for k in rows[0])):
        raise ValueError(f"invalid trial or summary {result}")
    data = dict(round=options.round, case=case, treatment=treatment, **params, **rows[0])
    validate(case, treatment, data)
    return data


def run(options):
    digest = hashlib.sha256(options.binary.read_bytes()).hexdigest()
    writer = None
    for case, treatment in plan(options.round):
        if options.case and options.case != case:
            continue
        data = once(options, case, treatment)
        if hashlib.sha256(options.binary.read_bytes()).hexdigest() != digest:
            raise RuntimeError("binary changed during a round")
        data["sha256"] = digest
        if writer is None:
            writer = csv.DictWriter(sys.stdout, data, lineterminator="\n")
            writer.writeheader()
        writer.writerow(data)
        sys.stdout.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("round", type=int, choices=ROUNDS)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--server-cpus", required=True)
    parser.add_argument("--case", choices=WORKLOADS, help="only run this workload")
    parser.add_argument("--runner", type=Path,
                        default=Path(__file__).resolve().parents[3] / "scripts" / "compare.py")
    run(parser.parse_args())
