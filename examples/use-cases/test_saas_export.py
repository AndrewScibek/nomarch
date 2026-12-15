from hashlib import sha256
from http.client import HTTPConnection
import json
import unittest
from unittest.mock import patch
import uuid

import saas_export
import simulate


class ExportTest(unittest.TestCase):
    def test_probe_checks_the_body_and_status(self):
        may, june = b"month,seats\nMay,12\n", b"month,seats\nJune,15\n"
        with saas_export.download_server({"may": may}, {"/old": "may", "/new": "may"}) as port:
            conn = HTTPConnection("127.0.0.1", port, timeout=2)
            try:
                conn.request("GET", "/new")
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), may)
            finally:
                conn.close()
            self.assertTrue(saas_export.matches(port, "/old", sha256(may).digest()))
            self.assertFalse(saas_export.matches(port, "/new", sha256(june).digest()))
            self.assertFalse(saas_export.matches(port, "/missing", sha256(may).digest()))

    def test_export_only_reports_the_verified_attempt(self):
        config = json.loads((simulate.HERE / "config.json").read_text())
        pipeline = next(p for p in config["pipelines"] if p["name"] == "saas-export")
        with patch.object(saas_export, "report") as send:
            lines = simulate.exercise("http://example.invalid", pipeline)
        services = {s["name"]: [] for s in pipeline["services"]}
        for call in send.call_args_list:
            origin, name, service, ids = call.args
            self.assertEqual((origin, name), ("http://example.invalid", "saas-export"))
            self.assertFalse(call.kwargs)
            services[service].extend(ids)
        first, second = services["accepted"]
        self.assertNotEqual(uuid.UUID(first), uuid.UUID(second))
        self.assertEqual(services.pop("downloadable"), [first, first])
        for ids in services.values():
            self.assertEqual(ids, [first, second])
        self.assertIn(f"event id {first} completed", lines[0])
        self.assertIn(f"event id {second} did not complete", lines[1])
        self.assertTrue(lines[1].endswith('10111 missing ["downloadable"]'))


if __name__ == "__main__":
    unittest.main()
