"""Check application probes and the HTTP contract shared by every example."""

from contextlib import closing
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
import sqlite3
from threading import Thread
import unittest
import uuid
from zipfile import ZipFile

import release_candidate
import simulate
import tenant_onboarding


class AttemptTests(unittest.TestCase):
    def test_owner_role_is_scoped_to_the_workspace_and_user(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
                CREATE TABLE members (workspace TEXT, user TEXT, role TEXT);
                INSERT INTO members VALUES ('moss', 'jo', 'owner');
                INSERT INTO members VALUES ('fern', 'jo', 'viewer');
                INSERT INTO members VALUES ('fern', 'lee', 'owner');
            """)
            self.assertTrue(tenant_onboarding.owns_workspace(db, "moss", "jo"))
            self.assertFalse(tenant_onboarding.owns_workspace(db, "fern", "jo"))
            self.assertFalse(tenant_onboarding.owns_workspace(db, "moss", "lee"))

    def test_published_bytes_and_content_must_both_match(self):
        smoke = release_candidate.smoke
        site = release_candidate.package("v1", include_styles=True)
        digest = sha256(site).digest()
        self.assertTrue(smoke(site, digest, "v1"))
        self.assertFalse(smoke(site, digest, "v2"))
        self.assertFalse(smoke(site, sha256(b"another build").digest(), "v1"))
        for bad in (b"not a ZIP", release_candidate.package("v1", include_styles=False)):
            self.assertFalse(smoke(bad, sha256(bad).digest(), "v1"))

    def test_stale_heading_in_comment_and_unsupported_zip_fail_cleanly(self):
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("index.html", b"<!-- <h1>v1</h1> -->" + release_candidate.page("v2"))
            archive.writestr("site.css", "body { color: navy }")
        site = bytearray(release_candidate.package("v1", include_styles=True))
        # Change the compression method for the first entry in both headers.
        site[8] = site[site.index(b"PK\x01\x02") + 10] = 255
        for bad in (data.getvalue(), bytes(site)):
            self.assertFalse(release_candidate.smoke(bad, sha256(bad).digest(), "v1"))

    def test_all_pipelines_send_only_ids_and_retry_the_right_attempt(self):
        requests = []

        class Capture(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                requests.append((self.path, self.headers["Content-Type"], json.loads(body)))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        config = json.loads((simulate.HERE / "config.json").read_text())
        with HTTPServer(("127.0.0.1", 0), Capture) as server:
            thread = Thread(target=server.serve_forever, args=(0.05,))
            thread.start()
            try:
                for pipeline in config["pipelines"]:
                    with self.subTest(pipeline=pipeline["name"]):
                        requests.clear()
                        labels = {}
                        lines = simulate.exercise(f"http://127.0.0.1:{server.server_port}", pipeline, labels=labels)
                        first, second = (line.split()[2] for line in lines)
                        self.assertNotEqual(uuid.UUID(first), uuid.UUID(second))
                        if pipeline["name"] == "tenant-onboarding":
                            self.assertEqual(labels, {first: "Studio · owner", second: "Garden · viewer"})
                        elif pipeline["name"] == "webhook-delivery":
                            self.assertEqual(labels, {first: "alert-41 · one ticket after retry", second: "alert-42 · still queued"})
                        else:
                            self.assertFalse(labels)
                        seen = {s["name"]: [] for s in pipeline["services"]}
                        for path, content, payload in requests:
                            self.assertEqual((path, content), ("/events", "application/json"))
                            self.assertEqual(set(payload), {"pipeline", "service", "events"})
                            self.assertEqual(payload["pipeline"], pipeline["name"])
                            seen[payload["service"]].extend(payload["events"])
                        last = [s["name"] for s in pipeline["services"] if s["required"]][-1]
                        self.assertEqual(simulate.summary(pipeline).split(),
                                         [pipeline["name"], "1", "complete,", "1", "missing", last])
                        self.assertIn(f'missing ["{last}"]', lines[1])
                        self.assertEqual(seen.pop(last), [first, first])
                        for ids in seen.values():
                            self.assertCountEqual(ids, [first, second])
            finally:
                server.shutdown()
                thread.join()
