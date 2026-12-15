"""Check the transaction and HTTP boundaries in the help-desk example."""

import http.client
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import call, Mock, patch

import outbox


def response(status=200, body=b"{}", retry_after=None):
    reply = Mock(status=status)
    reply.read.return_value = body
    reply.getheader.return_value = retry_after
    return reply


def full():
    return response(503, b'{"error":"pipeline event limit reached"}', "1")


class OutboxTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "helpdesk.db"
        printer = patch("outbox.print")
        printer.start()
        self.addCleanup(printer.stop)
        self.db = self.connect()
        outbox.initialize(self.db)
        self.conn = Mock()
        self.sent = []

        def capture(method, path, body, headers):
            self.assertFalse(self.db.in_transaction)
            self.assertEqual((method, path), ("POST", "/events"))
            self.assertEqual(headers, {"Content-Type": "application/json"})
            self.sent.append(json.loads(body))

        self.conn.request.side_effect = capture

    def connect(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        return db

    def test_failed_transaction_cannot_leave_an_orphaned_check_in(self):
        with self.assertRaises(sqlite3.IntegrityError), self.db:
            self.db.execute("INSERT INTO inbox VALUES ('alert', 'one')")
            self.assertEqual(outbox.pending(self.db, "persisted"), ["one"])
            self.db.execute("INSERT INTO inbox VALUES ('alert', 'two')")
        self.assertEqual(outbox.pending(self.db, "persisted"), [])
        self.assertEqual(self.db.execute("SELECT * FROM inbox").fetchall(), [])
        with self.assertRaises(ValueError):
            outbox.deliver(self.db, self.conn, "persisted")
        self.assertFalse(self.sent)

    def test_restart_replays_the_report_without_creating_more_tickets(self):
        attempts = [outbox.receive(self.db, name) for name in ("alert-a", "alert-b")]
        for attempt in attempts:
            outbox.create_ticket(self.db, attempt)
        stage = "effect-committed"
        self.conn.getresponse.side_effect = [response(), response()]
        outbox.send(self.conn, stage, outbox.pending(self.db, stage))
        self.db.close()
        self.db = self.connect()

        self.assertEqual(outbox.pending(self.db, stage), attempts)
        self.assertEqual(outbox.deliver(self.db, self.conn, stage), 0)
        self.assertEqual(self.sent, [
            {"pipeline": "webhook-delivery", "service": stage, "events": attempts}
        ] * 2)
        for attempt in attempts:
            outbox.create_ticket(self.db, attempt)
        self.assertEqual(self.db.execute("SELECT count(*) FROM tickets").fetchone()[0], 2)
        self.assertEqual(outbox.pending(self.db, stage), [])
        self.assertEqual(outbox.pending(self.db, "persisted"), attempts)

    @patch("outbox.time.sleep")
    def test_limit_rejection_preserves_the_batch_until_acknowledged(self, sleep):
        attempts = [outbox.receive(self.db, name) for name in ("a", "b", "c")]
        self.conn.getresponse.side_effect = [full(), full(), response()]

        def check_wait(delay):
            self.assertEqual(delay, 1)
            self.assertFalse(self.db.in_transaction)
            self.assertEqual(outbox.pending(self.db, "persisted"), attempts[:2])

        sleep.side_effect = check_wait
        self.assertEqual(outbox.deliver(self.db, self.conn, "persisted", retries=3), 2)
        self.assertEqual(sleep.call_args_list, [call(1), call(1)])
        self.assertEqual([row["events"] for row in self.sent], [attempts[:2]] * 3)
        self.assertEqual(outbox.pending(self.db, "persisted"), attempts[2:])

    @patch("outbox.time.sleep")
    def test_stop_after_the_last_retry_without_marking_delivery(self, sleep):
        attempt = outbox.receive(self.db, "pending")
        self.conn.getresponse.side_effect = [full(), full()]
        with self.assertRaisesRegex(RuntimeError, "Retry budget exhausted"):
            outbox.deliver(self.db, self.conn, "persisted", retries=1)
        sleep.assert_called_once_with(1)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(outbox.pending(self.db, "persisted"), [attempt])

    @patch("outbox.time.sleep")
    def test_unknown_or_uncertain_results_stay_pending_without_automatic_retry(self, sleep):
        attempt = outbox.receive(self.db, "pending")
        for reply in (response(400), response(503, b'{"error":"pipeline unavailable"}'),
                      response(503, b'{"error":"pipeline event limit reached"}'),
                      response(503, b'{"error":"pipeline queue full"}', "1"),
                      response(503, b"<html>Unavailable</html>", "1"),
                      response(503, b"\xff", "1"),
                      response(503, b'{"error":"pipeline queue full","error":"pipeline event limit reached"}', "1"),
                      response(200, b"unexpected"), http.client.RemoteDisconnected()):
            with self.subTest(reply=reply):
                self.sent.clear()
                self.conn.getresponse.side_effect = [reply]
                with self.assertRaises((RuntimeError, http.client.RemoteDisconnected)):
                    outbox.deliver(self.db, self.conn, "persisted", retries=2)
                self.assertEqual(len(self.sent), 1)
                self.assertEqual(outbox.pending(self.db, "persisted"), [attempt])
                sleep.assert_not_called()
