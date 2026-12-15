import unittest
from unittest.mock import patch

import capacity


class CapacityTests(unittest.TestCase):
    def test_monitor_retains_all_attempts_and_the_original_config_stays_intact(self):
        original = (capacity.HERE / "config.json").read_bytes()
        for seconds in (0, 60, 600):
            signup, checks, rollout = capacity.configuration(seconds)["pipelines"]
            self.assertEqual([p["name"] for p in (signup, checks, rollout)],
                             [capacity.SIGNUP, capacity.CHECKS, capacity.ROLLOUT])
            self.assertEqual(signup["max_tracked_events"], 37)
            self.assertFalse(signup["log_metadata"])
            self.assertNotIn("max_tracked_events", checks)
            self.assertFalse(checks["log_completions"])
            self.assertEqual(rollout["max_tracked_events"], 4)
            for pipeline in (signup, checks, rollout):
                self.assertGreater(pipeline["max_seconds_to_reach_end"], seconds)
        self.assertEqual((capacity.HERE / "config.json").read_bytes(), original)

    def test_unavailable_settings_are_distinct_from_zero(self):
        pipelines = capacity.configuration(60)["pipelines"]
        self.assertEqual(capacity.check_settings(set(), pipelines), [])
        caps = {
            'nomarch_tracking_limit_events{pipeline="tenant-onboarding"} 37',
            'nomarch_tracking_limit_events{pipeline="github-checks"} 0',
            'nomarch_tracking_limit_events{pipeline="k8s-rollout"} 4',
        }
        self.assertEqual(capacity.check_settings(caps, pipelines), ["max_tracked_events"])
        for line in caps:
            with self.assertRaises(RuntimeError):
                capacity.check_settings(caps - {line}, pipelines)

    @patch("capacity.time.sleep")
    @patch("capacity.fetch")
    def test_never_combine_counters_from_different_scrapes(self, fetch, sleep):
        tracked = b'nomarch_tracked_events{pipeline="k8s-rollout"} 4\n'
        completed = b'nomarch_events_completed_total{pipeline="k8s-rollout"} 4\n'
        fetch.side_effect = [None, tracked, completed, tracked + completed]
        wanted = {capacity.ROLLOUT: {"tracked_events": 4, "events_completed_total": 4}}
        lines = capacity.wait_for(1, wanted)
        self.assertEqual(len(lines), 2)
        self.assertEqual(fetch.call_count, 4)
        self.assertEqual(sleep.call_count, 3)
        fetch.side_effect = [tracked]
        with self.assertRaisesRegex(RuntimeError, "events_completed_total"):
            capacity.wait_for(1, wanted, timeout=0)


if __name__ == "__main__":
    unittest.main()
