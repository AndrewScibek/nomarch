"""Keep the two checkpoint definitions independent and scoped to a publication."""

from http.client import HTTPConnection
import json
from threading import Thread
import unittest
from unittest.mock import call, patch

import run


class RoomChangeTests(unittest.TestCase):
    def setUp(self):
        mock = patch.object(run, "report")
        self.report = mock.start()
        self.addCleanup(mock.stop)
        self.board = run.Schedule("private", "dashboard")

    def test_both_clients_can_receive_the_change_and_only_one_keep_it(self):
        event = self.board.publish()["id"]
        fresh = self.board.handle("/api/snapshot", {"id": event})
        self.assertEqual(fresh, {"revision": 42, "room": "Studio B", "id": event})
        for screen in ("stage", "lobby"):
            self.observe(event, screen, "received", fresh)
        self.assertTrue(self.observe(event, "stage", "current", fresh))
        self.assertFalse(self.observe(event, "lobby", "current", run.OLD))
        self.assertEqual(self.report.call_args_list, [
            call("private", "room-delivery", "published", [event]),
            call("private", "room-display", "published", [event]),
            call("private", "room-delivery", "stage-received", [event]),
            call("private", "room-delivery", "lobby-received", [event]),
            call("private", "room-display", "stage-current", [event]),
        ])

    def observe(self, event, screen, check, snapshot):
        return self.board.handle("/api/observe", {
            "id": event, "observedId": snapshot.get("id"), "screen": screen,
            "check": check, "revision": snapshot["revision"], "room": snapshot["room"],
        })["matched"]

    def test_matching_text_alone_cannot_confirm_another_publication(self):
        first, second = (self.board.publish()["id"] for _ in range(2))
        self.assertNotEqual(first, second)
        self.report.reset_mock()
        for other in (dict(run.NEW, id=first), dict(run.NEW, id=second, room="Studio A"),
                      dict(run.NEW, id=second, revision=41)):
            for check in ("received", "current"):
                self.assertFalse(self.observe(second, "lobby", check, other))
        self.report.assert_not_called()
        self.assertTrue(self.observe(second, "lobby", "current", dict(run.NEW, id=second)))
        self.report.assert_called_once_with("private", "room-display", "lobby-current", [second])

    def test_a_late_callback_cannot_start_another_window_but_the_report_is_readable(self):
        with patch.object(run.time, "monotonic", return_value=10):
            event = self.board.publish()["id"]
        with patch.object(run.time, "monotonic", return_value=10 + run.WINDOW), \
                patch.object(run, "get", return_value={"rows": []}) as lookup:
            with self.assertRaisesRegex(ValueError, "window closed"):
                self.observe(event, "stage", "current", dict(run.NEW, id=event))
            self.assertEqual(self.board.handle("/api/results", {"id": event}), {"rows": []})
            lookup.assert_called_once_with("dashboard", "/api/lookup", {"X-Nomarch-Event": event})
        self.assertEqual(self.report.call_count, 2)

    def test_window_and_names_match_the_example(self):
        self.assertEqual([p["max_seconds_to_reach_end"] for p in run.CONFIG["pipelines"]], [5, 5])
        for pipeline, check in zip(run.CONFIG["pipelines"], ("received", "current")):
            self.assertEqual([s["name"] for s in pipeline["services"] if s["required"]],
                             ["published", "stage-" + check, "lobby-" + check])

    def test_busy_lookup_is_retryable_without_resending_the_publication(self):
        change = self.board.publish()
        self.report.reset_mock()
        ready = {"limited": False, "rows": [{"id": change["id"]}]}
        with patch.object(run, "get", side_effect=[
                run.DashboardError("/api/lookup", 429), ready, run.DashboardError("/api/lookup", 404)
        ]):
            self.assertEqual(self.board.handle("/api/results", change), {"busy": True})
            self.assertEqual(self.board.handle("/api/results", change), ready)
            with self.assertRaises(run.DashboardError):
                self.board.handle("/api/results", change)
        self.report.assert_not_called()

    def test_temporary_listener_serves_the_files_and_routes_the_change(self):
        with run.ThreadingHTTPServer(("127.0.0.1", 0), run.handler(self.board)) as server:
            thread = Thread(target=server.serve_forever, args=(0.03,))
            thread.start()
            try:
                origin = f"http://127.0.0.1:{server.server_port}"

                def request(path, body=None):
                    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                    try:
                        if body is None:
                            conn.request("GET", path)
                        else:
                            conn.request("POST", path, json.dumps(body), {
                                "Origin": origin, "Content-Type": "application/json",
                            })
                        response = conn.getresponse()
                        content = response.read()
                        self.assertEqual(response.status, 200, content)
                        return content
                    finally:
                        conn.close()

                for path in ("/", "/style.css", "/board.js"):
                    self.assertTrue(request(path))
                self.assertEqual(json.loads(request("/api/previous"))["room"], "Studio A")
                change = json.loads(request("/api/publish", {}))
                fresh = json.loads(request("/api/snapshot", change))
                self.assertEqual(fresh["room"], "Studio B")
                self.assertEqual(fresh["id"], change["id"])
            finally:
                server.shutdown()
                thread.join()
