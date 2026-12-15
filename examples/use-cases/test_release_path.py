"""Check that each attempt stops at its first failed probe."""

from http.client import IncompleteRead
from io import BytesIO
import unittest
from unittest.mock import call, patch
import uuid
from zipfile import ZipFile

import release_path


class ReleasePathTests(unittest.TestCase):
    def test_unreachable_or_truncated_response_is_a_failed_probe(self):
        with patch("loopback.http.client.HTTPConnection") as client:
            conn = client.return_value
            conn.request.side_effect = ConnectionRefusedError()
            self.assertIsNone(release_path.fetch(1, "/site.zip"))
            conn.request.side_effect = None
            reply = conn.getresponse.return_value
            reply.status = 200
            reply.read.side_effect = IncompleteRead(b"v42")
            self.assertIsNone(release_path.fetch(1, "/version"))
            self.assertEqual(conn.close.call_count, 2)

    def test_each_attempt_has_one_uuid_and_only_reports_stages_it_reached(self):
        downloads = []

        def observe(port, path):
            data = real_fetch(port, path)
            downloads.append((path, data))
            return data

        real_fetch = release_path.fetch
        with patch.object(release_path, "fetch", observe), patch.object(release_path, "report") as send:
            attempts = release_path.exercise("http://example.invalid")

        self.assertEqual(len({uuid.UUID(event) for event in attempts}), 4)
        self.assertEqual([path for path, _ in downloads],
                         ["/site.zip", "/site.zip", "/version", "/site.zip", "/version"])
        for index in (0, 1, 3):
            with ZipFile(BytesIO(downloads[index][1])) as site:
                self.assertEqual("site.css" in site.namelist(), index != 0)
        self.assertEqual([downloads[i][1] for i in (2, 4)], [b"v41", b"v42"])

        stages = [
            ("github-checks", ("started", "rust-passed", "python-passed")),
            ("release-candidate", ("built", "signed", "published", "smoke-passed")),
            ("k8s-rollout", ("applied", "rollout-ready", "route-verified")),
        ]
        expected = []
        for event, counts in zip(attempts, [(2, 0, 0), (3, 3, 0), (3, 4, 2), (3, 4, 3)]):
            for (name, services), count in zip(stages, counts):
                expected.extend(call("http://example.invalid", name, step, [event])
                                for step in services[:count])
        self.assertEqual(send.call_args_list, expected)

    def test_missing_or_damaged_download_stops_rollout(self):
        for body in (None, b"bad response"):
            fetch_result = patch.object(release_path, "fetch", return_value=body)
            with self.subTest(body=body), fetch_result as fetch, patch.object(release_path, "report") as send:
                event = str(uuid.uuid4())
                release_path.attempt("http://example.invalid", event)
                fetch.assert_called_once()
                self.assertEqual(send.call_args_list[-1],
                                 call("http://example.invalid", "release-candidate", "published", [event]))


if __name__ == "__main__":
    unittest.main()
