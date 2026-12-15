"""Send one batch of check-ins to a configured Nomarch listener."""

import argparse
import http.client
import json
import os
from urllib.parse import urlsplit
import uuid


def payload(pipeline, service, events):
    return json.dumps({
        "pipeline": pipeline,
        "service": service,
        "events": [str(uuid.UUID(event)) for event in events],
    }, separators=(",", ":"))


def report(base_url, pipeline, service, events):
    url = urlsplit(base_url)
    if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
            or url.query or url.fragment or url.path not in ("", "/")):
        raise ValueError("NOMARCH_URL must be an HTTP(S) origin without credentials or a path")
    body = payload(pipeline, service, events)
    client = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = client(url.hostname, url.port, timeout=5)
    try:
        conn.request("POST", "/events", body, {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Nomarch returned HTTP {response.status}")
        if response.read(3) != b"{}":
            raise RuntimeError("unexpected response from Nomarch")
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pipeline")
    parser.add_argument("service")
    parser.add_argument("events", nargs="+", metavar="UUID")
    args = parser.parse_args()
    if not os.environ.get("NOMARCH_URL"):
        parser.error("set NOMARCH_URL to the trusted Nomarch origin first")
    try:
        report(os.environ["NOMARCH_URL"], args.pipeline, args.service, args.events)
    except (ValueError, OSError, RuntimeError, http.client.HTTPException) as error:
        parser.exit(1, f"Check-in failed: {error}\n")


if __name__ == "__main__":
    main()
