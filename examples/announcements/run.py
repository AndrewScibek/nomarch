"""Compare three ways to monitor release notes for SaaS workspaces."""

import argparse
import json
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "use-cases"))
from report import report
from simulate import DEFAULT_BINARY, report_lines, running_server, terminate


CONFIG = json.loads((HERE / "config.json").read_text())
WINDOW = CONFIG["pipelines"][0]["max_seconds_to_reach_end"]


def schedule():
    # One release, three independent attempts. Carry the selected route with each job.
    jobs = []
    for workspace, chat in (("Alder", False), ("Birch", True), ("Cedar", True)):
        route = "inbox-chat" if chat else "inbox-only"
        jobs.append(dict(id=str(uuid.uuid4()), release="r42", workspace=workspace,
                         chat=chat, pipelines=["always-chat", "optional-chat", route]))
    return jobs


def messages(directory, channel, expected):
    rows = (directory / (channel + ".jsonl")).read_text().splitlines()
    items = [json.loads(row) for row in rows]
    wanted = [{key: job[key] for key in ("id", "workspace", "release")} for job in expected]
    if items != wanted:
        raise RuntimeError(f"Unexpected {channel} messages\nExpected {wanted}\nReceived {items}")
    return {item["id"] for item in items}


def deliver(url, worker, directory, key, jobs):
    directory.mkdir()
    (directory / "plan.json").write_text(json.dumps(jobs))
    for job in jobs:
        for pipeline in job["pipelines"]:
            report(url, pipeline, "scheduled", [job["id"]])

    # Birch's job is delivered twice. Both workers read the same four jobs.
    queue = json.dumps([jobs[0], jobs[1], jobs[1], jobs[2]])
    port = str(urlsplit(url).port)
    for command in (["node", HERE / "inbox.mjs", port], [worker, port, key]):
        subprocess.run(command, input=queue, text=True, check=True, cwd=directory, timeout=15)
    messages(directory, "inbox", jobs)
    return messages(directory, "chat", jobs[1:2] if key == "release" else jobs[1:])


def outcomes(jobs, posted):
    # scheduled + inbox completes optional-chat before the chat worker starts.
    for job in jobs:
        sent = job["id"] in posted
        yield job, "always-chat", sent, 7 if sent else 3
        yield job, "optional-chat", True, 3
        if job["chat"]:
            yield job, "inbox-chat", sent, 7 if sent else 3
        else:
            yield job, "inbox-only", True, 3


def check(log, rows, verbose):
    expected = []
    for job, pipeline, complete, mask in rows:
        result = "completed" if complete else "did not complete"
        missing = "" if complete else ' missing ["chat"]'
        expected.append(f'event id {job["id"]} {result} pipeline "{pipeline}" : {mask:#034b}{missing}')
    actual = report_lines(log)
    if sorted(actual) != sorted(expected):
        raise RuntimeError(f"Expected {expected}\nReceived {actual}")
    if verbose:
        print("\n".join(actual))


def summary(key, jobs, posted, rows):
    print(f"\nDeduplicate by {key}")
    for job in jobs:
        state = "posted" if job["id"] in posted else "missing" if job["chat"] else "not requested"
        print(f'  {job["workspace"]}  {job["id"]}  inbox saved, chat {state}')
    for label, pipes in (("Always require chat", ("always-chat",)),
                         ("Make chat optional", ("optional-chat",)),
                         ("Select by workspace", ("inbox-only", "inbox-chat"))):
        misses = [job["workspace"] for job, pipe, ok, _ in rows if pipe in pipes and not ok]
        print(f"  {label:20}  missing chat: {', '.join(misses) or 'none'}")


def run(binary, directory, verbose):
    worker = directory / "chat"
    subprocess.run(["go", "build", "-trimpath", "-o", worker, "chat.go"],
                   check=True, cwd=HERE)
    runs = []
    with running_server(binary, CONFIG, directory) as (_, url, log):
        print(f"Waiting {WINDOW}s for startup suppression to end on {url}...", flush=True)
        time.sleep(WINDOW + 0.1)
        for key in ("release", "attempt"):
            jobs = schedule()
            posted = deliver(url, worker, directory / key, key, jobs)
            runs.append((key, jobs, posted, list(outcomes(jobs, posted))))
        time.sleep(WINDOW + 1.5)  # Include the next one-second expiry tick.
    check(log, [row for _, _, _, rows in runs for row in rows], verbose)
    for results in runs:
        summary(*results)
    print("\nVerified all 18 reports. Birch received just one copy per channel in each run.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    parser.add_argument("--reports", action="store_true", help="Print each Nomarch report")
    args = parser.parse_args()
    if not all(shutil.which(command) for command in ("go", "node")):
        parser.error("install Go and Node.js for the two workers")
    if not args.binary.is_file():
        parser.error("build Nomarch with cargo build --release --locked or pass --binary")
    with TemporaryDirectory() as directory:
        run(args.binary.resolve(), Path(directory).resolve(), args.reports)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
