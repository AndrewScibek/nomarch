"""Serve synthetic test data on a private local HTTP port."""

from contextlib import closing, contextmanager
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread


def fetch(port, path):
    """A missing or incomplete response cannot satisfy the application probe."""
    try:
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=3)) as conn:
            conn.request("GET", path)
            response = conn.getresponse()
            if response.status == 200:
                return response.read()
    except (OSError, http.client.HTTPException):
        return None
    return None


@contextmanager
def download_server(objects, links, content_type="application/octet-stream"):
    # Only the supplied objects are accessible. No filesystem access.
    class Download(BaseHTTPRequestHandler):
        timeout = 2

        def do_GET(self):
            key = links.get(self.path)
            if key is None or key not in objects:
                self.send_error(404)
                return
            data = objects[key]
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    with serve(Download) as port:
        yield port


@contextmanager
def serve(handler):
    with HTTPServer(("127.0.0.1", 0), handler) as server:
        worker = Thread(target=server.serve_forever, args=(0.05,))
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()
