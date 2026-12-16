"""Follow four attempts to ship v42 through tests, packaging and rollout."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import signal
import tempfile
import time
import uuid

from loopback import download_server, fetch
from release_candidate import package, smoke
from report import report
from simulate import DEFAULT_BINARY, HERE, WINDOW, report_lines, running_server, terminate


CHECKS, PACKAGE, ROLLOUT = "github-checks", "release-candidate", "k8s-rollout"
VERSION = "v42"


def attempt(origin, event, *, python_passed=True, include_styles=True, serving=VERSION):
    def seen(pipeline, service):
        report(origin, pipeline, service, [event])

    # Model the outcomes of the two jobs in github-actions.yml.
    seen(CHECKS, "started")
    seen(CHECKS, "rust-passed")
    if not python_passed:
        return
    seen(CHECKS, "python-passed")

    artifact = package(VERSION, include_styles)
    digest = sha256(artifact).digest()
    seen(PACKAGE, "built")
    seen(PACKAGE, "signed")  # Assume CI signed the artifact.
    with download_server({event: artifact}, {"/site.zip": event}, "application/zip") as port:
        seen(PACKAGE, "published")
        downloaded = fetch(port, "/site.zip")
    if downloaded is None or not smoke(downloaded, digest, VERSION):
        return
    seen(PACKAGE, "smoke-passed")

    # Model a successful apply and a ready Deployment. Probe a real local
    # HTTP route. It can still point to the previous build.
    seen(ROLLOUT, "applied")
    seen(ROLLOUT, "rollout-ready")
    with download_server({serving: serving.encode()}, {"/version": serving}, "text/plain") as port:
        if fetch(port, "/version") == VERSION.encode():
            seen(ROLLOUT, "route-verified")


def iter_attempts(origin, delay=0):
    outcomes = ({"python_passed": False}, {"include_styles": False}, {"serving": "v41"}, {})
    for index, outcome in enumerate(outcomes):
        if index and delay:
            time.sleep(delay)
        event = str(uuid.uuid4())
        attempt(origin, event, **outcome)
        yield event


def exercise(origin):
    return list(iter_attempts(origin))


def expected_reports(attempts):
    if len(set(attempts)) != 4:
        raise RuntimeError("Use a new UUID for each attempt")
    checks, packaging, rollout, success = attempts
    # A later stage has no record if the release stopped before reaching it.
    return [
        f'event id {checks} did not complete pipeline "{CHECKS}" : {3:#034b} missing ["python-passed"]',
        f'event id {packaging} did not complete pipeline "{PACKAGE}" : {7:#034b} missing ["smoke-passed"]',
        f'event id {rollout} did not complete pipeline "{ROLLOUT}" : {3:#034b} missing ["route-verified"]',
        *(f'event id {event} completed pipeline "{CHECKS}" : {7:#034b}' for event in attempts[1:]),
        *(f'event id {event} completed pipeline "{PACKAGE}" : {15:#034b}' for event in attempts[2:]),
        f'event id {success} completed pipeline "{ROLLOUT}" : {7:#034b}',
    ]


def configuration():
    config = json.loads((HERE / "config.json").read_text())
    config["pipelines"] = [p for p in config["pipelines"] if p["name"] in (CHECKS, PACKAGE, ROLLOUT)]
    for pipeline in config["pipelines"]:
        pipeline["max_seconds_to_reach_end"] = WINDOW
    return config


def run(binary, directory):
    with running_server(binary, configuration(), directory) as (_, origin, log):
        time.sleep(WINDOW + 0.1)
        attempts = exercise(origin)
        time.sleep(WINDOW + 1.5)
    actual, expected = report_lines(log), expected_reports(attempts)
    if sorted(actual) != sorted(expected):
        raise RuntimeError(f"Expected {expected}\nReceived {actual}")
    for number, event in enumerate(attempts, 1):
        print(f"Attempt {number} · {event}")
        for line in actual:
            if line.startswith(f"event id {event} "):
                print("  " + line.removeprefix(f"event id {event} "))
    print("Verified 4 attempts, 6 completed stages and 3 incomplete stages.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    binary = parser.parse_args().binary.resolve()
    if not binary.is_file():
        parser.error(f"missing {binary}, build the server at the repository root with 'cargo build --release --locked' or pass --binary")
    try:
        with tempfile.TemporaryDirectory() as work:
            run(binary, Path(work))
    except KeyboardInterrupt:
        parser.exit(130, "Stopped the release example.\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
