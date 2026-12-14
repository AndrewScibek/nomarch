import json
import os
import time
import unittest

from measure import build_batches, costs, process_clock, sample


class MeasureTests(unittest.TestCase):
    def test_partial_batch_counts_once_per_service(self):
        for complete, sizes in [(False, [4, 4, 1]), (True, [4, 4, 4, 4, 1, 1])]:
            batches, checkins = build_batches(9, 4, complete)
            self.assertEqual([len(json.loads(b)["events"]) for b in batches], sizes)
            self.assertEqual(checkins, sum(sizes))

    def test_cpu_and_writes_are_deltas(self):
        before = {"cpu_ns": 2_000_000, "syscw": 47}
        after = {"cpu_ns": 3_234_500, "syscw": 59}
        result = costs(before, after, [300_000, 100_000, 200_000], 10, 2_000_000)
        self.assertEqual(result["checkins"], 10)
        self.assertEqual(result["requests"], 3)
        self.assertEqual(result["cpu_ms"], 1.2345)
        self.assertEqual(result["cpu_ns_per_checkin"], 123450)
        self.assertEqual(result["write_syscalls"], 12)
        self.assertEqual(result["accepted_checkins_per_s"], 5000)
        self.assertEqual(result["http_p50_ms"], 0.2)
        self.assertEqual(result["http_p95_ms"], 0.3)
        self.assertEqual(result["http_p99_ms"], 0.3)

    def test_nearest_rank_for_tail_latencies(self):
        latencies = [i * 1000 for i in range(100, 0, -1)]
        before = {"cpu_ns": 0, "syscw": 0}
        result = costs(before, before, latencies, 100, 5_050_000)
        self.assertEqual(result["http_p50_ms"], 0.05)
        self.assertEqual(result["http_p95_ms"], 0.095)
        self.assertEqual(result["http_p99_ms"], 0.099)

    @unittest.skipUnless(os.path.exists("/proc/self/io"), "Linux only")
    def test_clock_counts_cpu_of_selected_process(self):
        clock = process_clock(os.getpid())
        before = time.process_time_ns()
        snapshot = sample(os.getpid(), clock)
        after = time.process_time_ns()
        self.assertLessEqual(before, snapshot["cpu_ns"])
        self.assertLessEqual(snapshot["cpu_ns"], after)
        self.assertGreaterEqual(snapshot["syscw"], 0)
        self.assertGreaterEqual(snapshot["peak"], snapshot["rss"])


if __name__ == "__main__":
    unittest.main()
