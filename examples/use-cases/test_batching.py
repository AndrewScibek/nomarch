"""Check webhook batch boundaries, timers and the two benchmark profiles."""

from collections import Counter
import json
import unittest
import uuid

import batching
import measure_batches


class BatchTests(unittest.TestCase):
    def test_retry_keeps_the_first_uuid_and_leaves_the_last_ticket_missing(self):
        attempts = [str(uuid.uuid4()) for _ in range(12)]
        events = list(batching.example(attempts))
        groups = list(batching.schedule(events, 4, 10))
        self.assertEqual(len(groups), 12)
        self.assertEqual(Counter(events), Counter(
            (ready, batch.service, event) for batch in groups for ready, event in batch.rows))
        for service in batching.STEPS:
            batches = [b for b in groups if b.service == service]
            self.assertEqual([(b.due_ms, len(b.rows), b.reason) for b in batches],
                             [(3, 4, "size"), (7, 4, "size"), (50, 1, "timer"), (70, 3, "timer")])
            seen = []
            for batch in batches:
                body = json.loads(batch.body())
                self.assertEqual(body["service"], service)
                self.assertEqual(body["pipeline"], "webhook-delivery")
                seen.extend(body["events"])
            last = attempts[0] if service == "effect-committed" else attempts[-1]
            self.assertEqual(seen, attempts[:-1] + [last])

    def test_an_arrival_on_the_deadline_starts_a_new_batch(self):
        rows = [(0, "persisted", "a"), (1, "published", "b"), (2, "published", "c"),
                (10, "persisted", "d"), (19, "published", "e")]
        batches = list(batching.schedule(rows, 2, 10))
        self.assertEqual([(b.due_ms, b.service, [v for _, v in b.rows]) for b in batches],
                         [(2, "published", ["b", "c"]), (10, "persisted", ["a"]),
                          (20, "persisted", ["d"]), (29, "published", ["e"])])
        self.assertEqual(len(list(batching.schedule(rows, 64, 0))), len(rows))
        self.assertEqual(list(batching.schedule([], 1, 10)), [])

    def test_invalid_inputs(self):
        for items, size, wait in [([], 0, 10), ([], 1, -1), ([(0, "unknown", "a")], 1, 1),
                                  ([(2, "persisted", "a"), (1, "published", "b")], 2, 1)]:
            with self.subTest(items=items, size=size, wait=wait), self.assertRaises(ValueError):
                list(batching.schedule(items, size, wait))

    def test_all_measurement_variants_keep_the_same_ids_and_deadlines(self):
        expected = {"burst": {1: 12288, 8: 1536, 64: 192, 512: 24},
                    "steady": {1: 1536, 4: 384, 64: 309}}
        for profile, limits in expected.items():
            ids, events = measure_batches.workload(profile, 1)
            self.assertEqual(len(set(ids)), len(ids))
            for limit, count in limits.items():
                with self.subTest(profile=profile, limit=limit):
                    batches = list(batching.schedule(events, limit, measure_batches.WAIT_MS))
                    self.assertEqual(len(batches), count)
                    times = [b.due_ms for b in batches]
                    self.assertEqual(times, sorted(times))
                    for service in batching.STEPS:
                        received = [event for b in batches if b.service == service for _, event in b.rows]
                        self.assertEqual(received, ids)
                    self.assertTrue(all(1 <= len(b.rows) <= limit for b in batches))
                    self.assertTrue(all(0 <= b.due_ms - at <= measure_batches.WAIT_MS
                                        for b in batches for at, _ in b.rows))


if __name__ == "__main__":
    unittest.main()
