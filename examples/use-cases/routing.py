"""Split a signup across two Nomarch processes, then route four signups by UUID."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import signal
import tempfile
import time
from uuid import UUID

from report import report
from simulate import DEFAULT_BINARY, HERE, WINDOW, report_lines, running_server, terminate


PIPELINE = "tenant-onboarding"
# Static inputs make the two destinations easy to check in other languages.
SPLIT, A, B, C, D = [f"c5e283c4-0ff6-4a3f-98fb-{n:012}" for n in range(5)]


def partition(pipeline, events, size):
    """Use the same ordered destination list for the lifetime of these attempts."""
    if size <= 0:
        raise ValueError("need at least one destination")
    groups = [[] for _ in range(size)]
    prefix = pipeline.encode("utf-8") + b"\0"
    for event in events:
        value = UUID(event)
        digest = sha256(prefix + value.bytes).digest()
        owner = int.from_bytes(digest[:8], "big") % size
        groups[owner].append(str(value))
    return groups


def send(urls):
    # A possible outcome when the workers connect to different backends.
    for service in ("workspace-created", "schema-ready", "welcome-email"):
        report(urls[0], PIPELINE, service, [SPLIT])
    report(urls[1], PIPELINE, "owner-access", [SPLIT])

    # Four new attempts. The workers disagree on order and batch boundaries.
    # The identity worker retries A. Rebuild the groups at each sender.
    for service, events in (
        ("workspace-created", [A, B, C, D]),
        ("schema-ready", [D, C, B, A]),
        ("welcome-email", [A, D, B, C]),
        ("owner-access", [B, C]),
        ("owner-access", [D, A, A]),
    ):
        for url, batch in zip(urls, partition(PIPELINE, events, len(urls))):
            if batch:
                report(url, PIPELINE, service, batch)


def verify(logs):
    for i, (mask, missing, completed) in enumerate((
        (0b1011, ["owner-access"], [A, C]),
        (0b0100, ["workspace-created", "schema-ready"], [B, D]),
    )):
        expected = [
            f'event id {SPLIT} did not complete pipeline "{PIPELINE}" : '
            f'{mask:#034b} missing {json.dumps(missing)}',
        ] + [
            f'event id {event} completed pipeline "{PIPELINE}" : {0b1111:#034b}'
            for event in completed
        ]
        actual = report_lines(logs[i])
        if sorted(actual) != sorted(expected):
            raise RuntimeError(f"Instance {i} expected {expected}\nReceived {actual}")
        for line in actual:
            print(f"Instance {i} · {line}")
    print("Verified two losses for one split UUID and one completion for each of four routed UUIDs.")


def run(binary, directory):
    config = json.loads((HERE / "config.json").read_text())
    config["pipelines"] = [p for p in config["pipelines"] if p["name"] == PIPELINE]
    config["pipelines"][0]["max_seconds_to_reach_end"] = WINDOW
    urls, logs = [], []
    with ExitStack() as stack:
        for i in range(2):
            work = directory / str(i)
            work.mkdir()
            _, url, log = stack.enter_context(running_server(binary, config, work))
            urls.append(url)
            logs.append(log)
        print(f"Waiting {WINDOW}s for startup suppression on {' and '.join(urls)}...", flush=True)
        time.sleep(WINDOW + 0.1)
        send(urls)
        time.sleep(WINDOW + 1.5)  # Include the next expiry tick.
    verify(logs)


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
        parser.exit(130, "Stopped the routing example.\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
