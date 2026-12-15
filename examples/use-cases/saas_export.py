"""A customer requests two CSV exports. Run via simulate.py saas-export."""

from contextlib import contextmanager
from hashlib import sha256
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
import uuid

from report import report


@contextmanager
def download_server(objects, links):
    # A tiny loopback stand-in for the application's download route. Only
    # these synthetic CSVs are available. No filesystem or cloud credentials.
    class Download(BaseHTTPRequestHandler):
        timeout = 2

        def do_GET(self):
            key = links.get(self.path)
            if key not in objects:
                self.send_error(404)
                return
            data = objects[key]
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Download) as server:
        worker = Thread(target=server.serve_forever, args=(0.05,))
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()


def matches(port, path, expected):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        return response.status == 200 and sha256(response.read()).digest() == expected
    finally:
        conn.close()


def exercise_export(base_url):
    def check_in(service, attempt):
        report(base_url, "saas-export", service, [attempt])

    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    expected, objects, links = {}, {}, {}
    for attempt, month, seats in ((first, "May", 12), (second, "June", 15)):
        check_in("accepted", attempt)
        data = f"month,seats\n{month},{seats}\n".encode()
        expected[attempt] = sha256(data).digest()
        check_in("rendered", attempt)
        objects[attempt] = data
        check_in("stored", attempt)

        # The customer receives both links, but a stale lookup points
        # June's link at the May object. Both downloads return HTTP 200.
        links[f"/exports/{attempt}"] = first
        check_in("notified", attempt)

    with download_server(objects, links) as port:
        # The May probe retries once. Only a verified download gets credit.
        for attempt in (first, first, second):
            if matches(port, f"/exports/{attempt}", expected[attempt]):
                check_in("downloadable", attempt)
    return first, second
