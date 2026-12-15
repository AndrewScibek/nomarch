import json
import unittest
from unittest.mock import patch
import uuid

import simulate
import webhook


class WebhookTest(unittest.TestCase):
    def test_retries_keep_the_attempt_and_only_report_checkin_fields(self):
        deliveries, ticket_snapshots = [], []
        receive, create_ticket = webhook.receive, webhook.create_ticket

        def record_delivery(db, delivery):
            attempt = receive(db, delivery)
            self.assertFalse(db.in_transaction)
            deliveries.append((delivery, attempt))
            return attempt

        def record_ticket(db, attempt):
            create_ticket(db, attempt)
            self.assertFalse(db.in_transaction)
            ticket_snapshots.append(db.execute("SELECT id, attempt FROM tickets").fetchall())

        config = json.loads((simulate.HERE / "config.json").read_text())
        pipeline = next(p for p in config["pipelines"] if p["name"] == "webhook-delivery")
        with patch.multiple(webhook, receive=record_delivery, create_ticket=record_ticket), \
                patch("report.http.client.HTTPConnection") as client:
            connection = client.return_value
            connection.getresponse.return_value.status = 200
            connection.getresponse.return_value.read.return_value = b"{}"
            expected_reports = simulate.exercise("http://127.0.0.1:1", pipeline)

        first, second = deliveries[0][1], deliveries[1][1]
        self.assertNotEqual(first, second)
        self.assertEqual([uuid.UUID(event).version for event in (first, second)], [4, 4])
        self.assertEqual(deliveries, [("alert-41", first), ("alert-42", second), ("alert-41", first)])
        self.assertEqual(len(ticket_snapshots[0]), 1)
        self.assertEqual(ticket_snapshots[0][0][1], first)
        self.assertEqual(ticket_snapshots, [ticket_snapshots[0], ticket_snapshots[0]])

        payloads = []
        for request in connection.request.call_args_list:
            method, path, body, headers = request.args
            self.assertEqual((method, path, headers), ("POST", "/events", {"Content-Type": "application/json"}))
            payloads.append(json.loads(body))
        self.assertEqual(payloads, [
            {"pipeline": "webhook-delivery", "service": service, "events": [event]}
            for service, event in [
                ("persisted", first), ("published", first),
                ("persisted", second), ("published", second),
                ("effect-committed", first), ("effect-committed", first),
            ]
        ])
        self.assertEqual(expected_reports, [
            f'event id {first} completed pipeline "webhook-delivery" : {7:#034b}',
            f'event id {second} did not complete pipeline "webhook-delivery" : '
            f'{3:#034b} missing ["effect-committed"]',
        ])
