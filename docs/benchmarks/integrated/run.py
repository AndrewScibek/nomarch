"""Run the same ordered HTTP requests against four fresh local processes."""

import argparse
import csv
import hashlib
import importlib.util
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from typing import NamedTuple


class Workload(NamedTuple):
    mode: str
    layout: str
    events: int
    batch: int
    checkins: int
    posts: int
    completions: int


CASES = {
    "ordered": Workload("complete", "compact", 100000, 2500, 200000, 80, 100000),
    "shuffled": Workload("shuffled", "compact", 100000, 2500, 200000, 80, 100000),
    "missing": Workload("missing", "compact", 100000, 2500, 100000, 40, 0),
    "medium": Workload("complete", "compact", 32768, 128, 65536, 512, 32768),
    "single": Workload("complete", "compact", 256, 1, 512, 512, 256),
    "pretty": Workload("complete", "pretty", 100000, 2500, 200000, 80, 100000),
    "tagged": Workload("complete", "meta-last", 100000, 2500, 200000, 80, 100000),
    "tagged-shuffle": Workload("shuffled", "meta-last", 100000, 2500, 200000, 80, 100000),
    "onboarding": Workload("onboarding", "compact", 100000, 2500, 250000, 100, 0),
    "fanout": Workload("fanout", "compact", 100000, 2500, 549234, 223, 0),
    "mixed": Workload("mixed", "compact", 100000, 2500, 570079, 232, 70000),
}
# The ancestor neither records batch metadata nor names missing services.
# For these cases use a second run of the published binary as a noise check.
COMMON = {"ordered", "shuffled", "missing", "medium", "single", "pretty"}
ROUNDS = range(1, 13)
REVISIONS = {
    "published": "939dd2fcd2069e4e2cfaff6fa0897215d912dc77",
    "settings": "fe3f0efae715903641daae932dcfc513a625a53b",
    "candidate": "edb7d3b5b34985706052c9715bd3d8d4ec944448",
    "ancestor": "9d4a6b055f59a6bdd6d834aa227e3c7c0713616d",
}
BUILDS = tuple(REVISIONS)
BASE = Path(__file__).resolve().parent
LOCAL_RUNNER = BASE.parents[2] / "scripts/compare.py"
RUNNER_SHA256 = "68b5abed4d67c8a49bf8c023576a0c0738cd03b1da0242e2770b1eef72dc9edd"


def variants(case):
    return (*BUILDS[:3], "ancestor" if case in COMMON else "repeat")


def sequence(number):
    order = list(CASES)
    random.Random(20260300 + number).shuffle(order)
    for case in order:
        labels = variants(case)
        offset = number - 1 + list(CASES).index(case)
        # A balanced Latin square. Each directed pair of neighbors appears
        # three times, and each label goes first three times in twelve.
        for i in (0, 1, 3, 2):
            yield case, labels[(i + offset) % 4]


def recorded_runner():
    if LOCAL_RUNNER.is_file():
        source = LOCAL_RUNNER.read_bytes()
        if hashlib.sha256(source).hexdigest() == RUNNER_SHA256:
            return source
    revision = REVISIONS["candidate"]
    try:
        source = subprocess.check_output(
            ["git", "cat-file", "blob", f"{revision}:scripts/compare.py"],
            cwd=BASE, stderr=subprocess.PIPE,
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""},
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise RuntimeError(
            f"Need scripts/compare.py from {revision}. See 'Rebuild a recorded revision' "
            "in docs/benchmarks/README.md."
        ) from error
    if hashlib.sha256(source).hexdigest() != RUNNER_SHA256:
        raise ValueError("unexpected comparison runner digest")
    return source


def engine(path=None):
    if path is None:
        # Load the verified bytes, independent of local edits and cached bytecode.
        source = recorded_runner()
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "compare.py"
            script.write_bytes(source)
            return engine(script)
    spec = importlib.util.spec_from_file_location("comparison", path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    return runner


def prepare(runner, spec, cpus, ancestor):
    options = SimpleNamespace(**spec._asdict(), server_cpus=cpus, processor_cpu=True,
                              allow_shutdown_stderr=[ancestor], logging=None, window=2,
                              cycles=1, align=True)
    bodies, expected = runner.workload(options)
    bodies = tuple(bytes(body) for body in bodies)
    expected_counts = (spec.checkins, spec.completions, spec.events - spec.completions, 0)
    if (len(bodies) != spec.posts or max(map(len, bodies)) > 512 * 1024 or len(expected) != spec.events
            or runner.counts(spec.mode, expected) != expected_counts):
        raise ValueError(f"unexpected workload {spec}")
    # Length prefixes preserve batch boundaries in the fingerprint.
    digest = hashlib.sha256()
    for body in bodies:
        digest.update(len(body).to_bytes(4, "big"))
        digest.update(body)
    return options, bodies, expected, digest.hexdigest()


def build_hashes(manifest):
    digests = {}
    for row in manifest.read_text().splitlines():
        name, revision, sha = row.split()
        if REVISIONS.get(name) != revision or name in digests or not re.fullmatch("[a-f0-9]{64}", sha):
            raise ValueError(f"unexpected entry in {manifest}: {row}")
        digests[name] = sha
    if len(set(digests.values())) != len(BUILDS):
        raise ValueError("expected four distinct server builds")
    return digests


def check_binaries(directory):
    digests = build_hashes(directory / "builds.txt")
    for name, sha in digests.items():
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != sha:
            raise ValueError(f"binary does not match the build manifest for {name}")
    return digests


def run(args):
    runner = engine(args.runner)
    paths = {name: args.directory / name for name in BUILDS}
    digests = check_binaries(args.directory)
    writer = active = None
    for case, label in sequence(args.round):
        if args.case and args.case != case:
            continue
        if active != case:
            active = case
            spec = CASES[case]
            options, bodies, expected, requests = prepare(runner, spec, args.server_cpus, paths["ancestor"])
        name = "published" if label == "repeat" else label
        binary = paths[name]
        result = runner.measure(options, binary, bodies, expected)
        if hashlib.sha256(binary.read_bytes()).hexdigest() != digests[name]:
            raise ValueError(f"{name} changed during measurement")
        if result.pop("checkins") != spec.checkins:
            raise ValueError("wrong number of observations")
        row = dict(round=args.round, case=case, build=label, **spec._asdict(), **result,
                   requests_sha256=requests, binary_sha256=digests[name])
        if writer is None:
            writer = csv.DictWriter(sys.stdout, fieldnames=row, lineterminator="\n")
            writer.writeheader()
        writer.writerow(row)
        sys.stdout.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("round", type=int, choices=ROUNDS)
    parser.add_argument("directory", type=Path, help="output of build-comparison.sh with --integrated")
    parser.add_argument("--case", choices=CASES, help="run only one group of four processes")
    parser.add_argument("--runner", type=Path, help="use a custom comparison script instead of the recorded one")
    parser.add_argument("--server-cpus", required=True, help="Linux CPU list for each server")
    run(parser.parse_args())
