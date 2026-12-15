"""Exercise ownership independently of the HTTP servers in routing.py."""

import unittest
from unittest.mock import patch
from uuid import UUID

from routing import A, B, C, D, PIPELINE, SPLIT, partition, send


class RoutingTests(unittest.TestCase):
    def test_batch_boundaries_order_and_uuid_spelling_do_not_change_owner(self):
        self.assertEqual(partition(PIPELINE, [A, B, C, D], 2), [[A, C], [B, D]])
        self.assertEqual(partition(PIPELINE, [D, C, B, A], 2), [[C, A], [D, B]])
        self.assertEqual(partition(PIPELINE, [A.upper(), UUID(A).hex, B], 2), [[A, A], [B]])
        self.assertEqual(partition(PIPELINE, [], 2), [[], []])
        self.assertEqual(partition(PIPELINE, [A, D], 1), [[A, D]])

    def test_pipeline_name_and_destination_count_are_part_of_the_contract(self):
        self.assertEqual(partition(PIPELINE, [A, B, C, D], 7), [[B], [C], [], [], [A, D], [], []])
        self.assertEqual(partition("café ☕", [A, B, C, D], 7), [[], [A], [D], [], [], [B, C], []])
        self.assertEqual(partition(PIPELINE, [A], 3), [[], [], [A]])
        with self.assertRaises(ValueError):
            partition(PIPELINE, [A], 0)
        with self.assertRaises(ValueError):
            partition(PIPELINE, ["not a UUID"], 2)

    @patch("routing.report")
    def test_every_worker_uses_the_same_destination_for_each_routed_id(self, capture):
        send(["left", "right"])
        for url, group in (("left", [A, C]), ("right", [B, D])):
            seen = {}
            for call in capture.call_args_list:
                target, pipeline, service, events = call.args
                self.assertEqual(pipeline, PIPELINE)
                self.assertTrue(events)
                if target == url:
                    for event in events:
                        seen.setdefault(event, []).append(service)
            self.assertCountEqual(seen, [SPLIT, *group])
            split_steps = ["workspace-created", "schema-ready", "welcome-email"]
            self.assertEqual(seen[SPLIT], split_steps if url == "left" else ["owner-access"])
            for event in group:
                self.assertEqual(seen[event], split_steps + ["owner-access"] * (2 if event == A else 1))
