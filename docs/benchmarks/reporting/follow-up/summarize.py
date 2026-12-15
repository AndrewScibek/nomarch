"""Rebuild paired deltas from the report writer's follow-up measurements."""

from collections import defaultdict
import csv
from math import isfinite
from pathlib import Path
from statistics import median, quantiles


# Pairs, IDs, check-ins, requests and completions in each process.
BURSTS = {
    "tenant": (6, 100000, 250000, 50, 0),
    "github": (4, 100000, 200000, 40, 0),
    "export": (4, 100000, 295000, 59, 0),
    "homogeneous": (4, 100000, 100000, 20, 0),
    "homogeneous-quiet": (6, 100000, 100000, 20, 0),
    "optional": (4, 100000, 500079, 104, 0),
    "heterogeneous": (4, 100000, 549234, 113, 0),
    "mixed": (4, 100000, 570079, 118, 70000),
}
COMPLETE = {
    name: (pairs, 300000, 600000, 120, 300000)
    for name, pairs in (("candidate", 8), ("same", 4))
}
PACED = {
    name + "-" + block: (pairs, 200000, 1110073, 500, 110000)
    for name in ("uncapped", "capped") for block, pairs in (("a", 2), ("b", 4))
}


def read_pairs(path, expected):
    paced = expected == PACED
    blocks = defaultdict(list)
    with path.open(newline="") as file:
        for row in csv.DictReader(file):
            block = row.pop("block")
            binary = row.pop("binary")
            data = {k: float(v) for k, v in row.items()}
            if not all(isfinite(x) and x >= 0 for x in data.values()):
                raise ValueError(f"{block} invalid reading")
            blocks[block].append((binary, data))
    if blocks.keys() != expected.keys():
        raise ValueError(f"{path} has unexpected or missing workloads")

    result = defaultdict(list)
    for block, (pairs, ids, checkins, requests, completed) in expected.items():
        rows = blocks[block]
        if len(rows) != 2 * pairs:
            raise ValueError(f"{block} expected {pairs} pairs")
        for pos, (binary, data) in enumerate(rows):
            # Trial numbers reset at the start of each block.
            trial = pos // 2 + 1
            is_control = pos % 4 in (0, 3)
            label = "control" if is_control else ("same" if block == "same" else "candidate")
            if (binary != label or data["position"] != 1 + pos % 2
                    or data["pair" if paced else "trial"] != trial):
                raise ValueError(f"{block} unexpected order at run {pos + 1}")
            if (data["ids"] != ids or data["checkins"] != checkins
                    or data["all_requests" if paced else "requests"] != requests
                    or data["completions" if paced else "completed_reports"] != completed
                    or data["losses" if paced else "loss_reports"] != ids - completed
                    or data["report_bytes"] != rows[0][1]["report_bytes"]):
                raise ValueError(f"{block} inconsistent work at run {pos + 1}")
            if data["peak_KiB"] < max(data["idle_KiB"], data["live_KiB"], data["drained_KiB"]):
                raise ValueError(f"{block} invalid memory high-water mark")
            if paced:
                # One request can straddle the first loss write.
                transition = requests - data["early_requests"] - data["steady_requests"]
                if data["expiry_seconds"] < 7 or transition not in (0, 1) or not data["steady_requests"]:
                    raise ValueError(f"{block} incomplete overlap")
            else:
                drained = data["cpu_drained_ms"] * 1e6 / ids
                if abs(drained - data["cpu_drained_ns_per_line"]) > .0001:
                    raise ValueError(f"{block} inconsistent CPU measurements")
            if pos % 2:
                a, b = rows[pos - 1][1], data
                name = block.rsplit("-", 1)[0] if paced else block
                result[name].append((b, a) if is_control else (a, b))
    return result


def changes(pairs, field):
    baseline = [a[field] for a, _ in pairs]
    other = [b[field] for _, b in pairs]
    delta = [100 * (b / a - 1) for a, b in zip(baseline, other)]
    first = [d for d, (a, _) in zip(delta, pairs) if a["position"] == 1]
    second = [d for d, (a, _) in zip(delta, pairs) if a["position"] == 2]
    q1, mid, q3 = quantiles(delta, n=4, method="inclusive")
    return (median(baseline), median(other), mid, q1, q3,
            sum(d < 0 for d in delta), median(first), median(second))


def show(directory):
    runs = []
    for suite, workloads in (("burst", BURSTS), ("complete", COMPLETE), ("paced", PACED)):
        data = read_pairs(directory / f"{suite}.csv", workloads)
        for name, pairs in data.items():
            print(f"{suite} / {name} ({len(pairs)} pairs)")
            fields = ["cpu_drained_ns_per_line", "accepted_per_s", "p95_ms"]
            if suite == "paced":
                fields = ["tracker_cpu_ns_per_id", "drained_cpu_ns_per_id", "ids_per_s",
                          "all_p95_ms", "all_p99_ms", "steady_p95_ms"]
            elif suite == "complete":
                fields.insert(0, "tracker_before_expiry_ns_per_line")
            else:
                fields.insert(0, "tracker_expiry_ns_per_loss")
                if name == "mixed":
                    fields.append("process_completion_ns_per_success")
            for field in fields:
                left, right, mid, lo, hi, lower, first, second = changes(pairs, field)
                print(f"  {field:34} {left:10.2f} → {right:10.2f}  {mid:+7.2f}% "
                      f"[{lo:+7.2f}, {hi:+7.2f}]  lower {lower}/{len(pairs)}  "
                      f"control first {first:+.2f}%  second {second:+.2f}%")
            runs.extend(row for pair in pairs for row in pair)
    print(f"{len(runs):,} processes")
    for field, alternate in (("ids", ""), ("checkins", ""), ("requests", "all_requests"),
                             ("completed_reports", "completions"), ("loss_reports", "losses")):
        total = sum(row[field] if field in row else row[alternate] for row in runs)
        print(f"{total:,.0f} {field}")


if __name__ == "__main__":
    show(Path(__file__).resolve().parent)
