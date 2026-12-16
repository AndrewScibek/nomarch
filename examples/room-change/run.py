"""Run a conference schedule, Nomarch and its dashboard on private loopback ports."""

import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
from threading import Lock
import time
import uuid


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "ui/checks"), str(ROOT / "examples/use-cases")]
from live import DashboardError, get, listener, LOCAL, sample, terminate
from report import report


DELIVERY, DISPLAY = "room-delivery", "room-display"
OLD = {"revision": 41, "room": "Studio A"}
NEW = {"revision": 42, "room": "Studio B"}
CONFIG = json.loads((HERE / "config.json").read_text())
WINDOW = CONFIG["pipelines"][0]["max_seconds_to_reach_end"]


class Schedule:
    def __init__(self, tracker, dashboard):
        self.tracker = tracker
        self.dashboard = dashboard
        self.changes = {}
        self.lock = Lock()
        self.reader = Lock()

    def publish(self):
        event = str(uuid.uuid4())
        now = time.monotonic()
        with self.lock:
            # Keep a short local lookup history and leave room for the tracker to expire IDs.
            self.changes = {k: t for k, t in self.changes.items() if now - t < 120}
            if len(self.changes) >= 100:
                raise ValueError("Wait for a previous exercise to leave the two-minute history.")
            self.changes[event] = now
        for pipeline in (DELIVERY, DISPLAY):
            report(self.tracker, pipeline, "published", [event])
        return {"id": event}

    def handle(self, path, data):
        if path == "/api/publish":
            return self.publish()
        event = data.get("id")
        with self.lock:
            started = self.changes.get(event) if isinstance(event, str) else None
        if started is None:
            raise ValueError("Publish a room change first.")
        if path == "/api/results":
            # The dashboard admits one read at a time. Share it between tabs.
            with self.reader:
                try:
                    return get(self.dashboard, "/api/lookup", {"X-Nomarch-Event": event})
                except DashboardError as error:
                    if error.status == 429:  # Someone is using Look up UUID in the dashboard.
                        return {"busy": True}
                    raise
        if time.monotonic() - started >= WINDOW:
            raise ValueError("The check-in window closed. Run the example again.")
        if path == "/api/snapshot":
            return dict(NEW, id=event)
        if path != "/api/observe":
            raise ValueError("Unknown request.")
        screen, check = data.get("screen"), data.get("check")
        if screen not in ("stage", "lobby") or check not in ("received", "current"):
            raise ValueError("Unknown display or check.")
        # Compare the actual response or rendered text with this publication.
        matched = (data.get("observedId") == event and data.get("revision") == NEW["revision"]
                   and data.get("room") == NEW["room"])
        if matched:
            pipeline = DELIVERY if check == "received" else DISPLAY
            report(self.tracker, pipeline, f"{screen}-{check}", [event])
        return {"matched": matched}


def handler(schedule):
    files = {"/": ("index.html", "text/html"), "/board.js": ("board.js", "text/javascript"),
             "/style.css": ("style.css", "text/css")}

    class Board(BaseHTTPRequestHandler):
        timeout = 4

        def send(self, status, kind, body):
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def reply(self, status, data):
            self.send(status, "application/json", json.dumps(data).encode())

        def local(self):
            host = f"127.0.0.1:{self.server.server_port}"
            return self.headers.get("Host") == host and (
                self.command == "GET" or self.headers.get("Origin") == "http://" + host)

        def do_GET(self):
            if not self.local():
                return self.reply(403, {"error": "Use the printed address."})
            if self.path == "/api/previous":
                return self.reply(200, dict(OLD, dashboard=f"http://{schedule.dashboard}/#reports?pipeline={DISPLAY}"))
            if self.path in files:
                name, kind = files[self.path]
                return self.send(200, kind, (HERE / name).read_bytes())
            if self.path == "/favicon.ico":
                return self.send(204, "image/x-icon", b"")
            self.reply(404, {"error": "Unknown page."})

        def do_POST(self):
            if not self.local():
                return self.reply(403, {"error": "Use the printed address."})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 1024 or self.headers.get_content_type() != "application/json":
                    raise ValueError("Expected a small JSON message.")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Expected a JSON object.")
                body = schedule.handle(self.path, data)
            except ValueError as error:
                return self.reply(400, {"error": str(error)})
            except (OSError, http.client.HTTPException, RuntimeError):
                return self.reply(503, {"error": "A local check failed. Try another run."})
            self.reply(200, body)

        def log_message(self, *args):
            pass

    return Board


def run(directory, server, ui):
    config, log = directory / "config.json", directory / "nomarch.log"
    config.write_text(json.dumps(CONFIG))
    with listener([server], log) as (tracker, target):
        started = time.monotonic()
        origin = "http://" + target
        command = [ui, "-listen", LOCAL, "-nomarch", origin, "-interval", "2s",
                   "-config", config, "-reports", log, "-lookup"]
        with listener(command, directory / "ui.log") as (dashboard, address):
            sample(address, 0)
            time.sleep(max(0, started + WINDOW + 0.1 - time.monotonic()))
            with ThreadingHTTPServer(("127.0.0.1", 0), handler(Schedule(origin, address))) as app:
                app.timeout = 0.3
                print(f"Open http://127.0.0.1:{app.server_port}/")
                print("Press Ctrl+C to stop the schedule, dashboard and Nomarch.", flush=True)
                while tracker.poll() is None and dashboard.poll() is None:
                    app.handle_request()
                raise RuntimeError("An example process stopped unexpectedly.")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    server, ui = ROOT / "target/release/nomarch", ROOT / "ui/nomarch-ui"
    if not server.is_file() or not ui.is_file():
        raise SystemExit("Run 'make room-change' from the repository root to build both binaries.")
    print(f"Waiting {WINDOW}s for startup suppression to end...", flush=True)
    try:
        with TemporaryDirectory() as work:
            run(Path(work), server, ui)
    except KeyboardInterrupt:
        pass
