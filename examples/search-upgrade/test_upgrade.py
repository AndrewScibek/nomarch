"""Check the paired search example and the saved response contract."""

import itertools
import json
import unittest
from unittest.mock import patch

import course_search as courses
import paired
import replay


class SearchUpgradeTests(unittest.TestCase):
    def test_both_versions_answer_five_requests_but_different_probes_fail(self):
        with patch.object(courses, "fetch", wraps=courses.fetch) as request:
            snapshot = courses.capture()
        self.assertEqual(request.call_count, 10)
        paths = [call.args[1] for call in request.call_args_list]
        self.assertIn("/current?q=C%2B%2B", paths)
        self.assertIn("/candidate?q=C%2B%2B", paths)
        for side in replay.SIDES:
            self.assertEqual(snapshot[side].keys(), snapshot["expected"].keys())
        self.assertEqual(snapshot["current"]["plus"], ["cpp"])
        self.assertEqual(snapshot["candidate"]["plus"], ["c", "cpp", "csharp"])
        probes = replay.compare(snapshot)
        self.assertEqual({name: replay.classify(pair) for name, pair in probes.items()}, {
            "plus": "regression", "accent": "recovered", "recent": "both failed",
            "case": "still passes", "empty": "still passes",
        })
        for side in replay.SIDES:
            self.assertEqual(sum(all(pair[side]) for pair in probes.values()), 3)
        self.assertEqual(replay.missing(probes["plus"]["candidate"]), ["no-extras"])
        self.assertEqual(replay.missing(probes["accent"]["current"]), ["expected-present"])

    def test_fix_preserves_punctuation_and_rebuilds_the_snapshot(self):
        fixed = courses.capture(fixed=True)
        self.assertEqual(fixed["candidate"], fixed["expected"])
        self.assertEqual(fixed["current"], courses.capture()["current"])
        self.assertEqual(courses.key("Re\u0301sume\u0301 clinic", "fixed"), "resume clinic")

    def test_intentional_empty_results_are_different_from_no_reply(self):
        with patch.object(courses, "fetch", return_value=None):
            probes = replay.compare(courses.capture())
        self.assertEqual(replay.observations(probes)["empty"]["search-candidate"], {"planned"})
        self.assertEqual(replay.missing(replay.checks([], None)), ["answered", "expected-present", "no-extras"])
        self.assertEqual(replay.missing(replay.checks([], [])), [])
        self.assertEqual(replay.missing(replay.checks([], ["stray"])), ["no-extras"])

    def test_order_is_free_but_extras_duplicates_and_missing_ids_are_distinct(self):
        wanted = ["a", "b"]
        for n in range(5):
            for actual in itertools.product("abc", repeat=n):
                flags = replay.checks(wanted, actual)
                self.assertEqual(all(flags), sorted(actual) == wanted)
                self.assertEqual(flags[2], "a" in actual and "b" in actual)
                self.assertEqual(flags[3], "c" not in actual and actual.count("a") < 2 and actual.count("b") < 2)
        self.assertEqual(replay.missing(replay.checks(wanted, ["b", "c"])), ["expected-present", "no-extras"])

    def test_the_same_uuid_reaches_each_side_without_titles_or_result_ids(self):
        sample = {"expected": {"topic": ["secret-title"]},
                  "current": {"topic": ["secret-title"]}, "candidate": {"topic": []}}
        cases = replay.observations(replay.compare(sample))
        with patch.object(paired, "report") as request:
            paired.send("http://example.invalid", paired.layout(replay.CONFIG, cases), cases, {"topic": "event"})
        calls = [(c.args[1], c.args[2], c.args[3]) for c in request.call_args_list]
        self.assertEqual(calls,
                         [("search-current", step, ["event"]) for step in replay.STEPS] +
                         [("search-candidate", step, ["event"]) for step in ("planned", "answered", "no-extras")])

    def test_saved_results_must_match_a_nonempty_plan(self):
        base = {"expected": {"empty": []}, "current": {}, "candidate": {}}
        for change in ({"expected": {}}, {"expected": {"invalid key": []}}, {"expected": {"a": ["a", "a"]}},
                       {"expected": {str(i): [] for i in range(replay.LIMIT + 1)}},
                       {"current": {"other": []}}, {"candidate": {"empty": None}}, {"current": []},
                       {"candidate": {"empty": [1]}}, {"current": {"empty": [" "]}}, {"extra": []}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replay.compare({**base, **change})
        for raw in ('{"expected":{},"expected":{}}', '{"current":{"x":[],"x":["a"]}}'):
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                json.loads(raw, object_pairs_hook=replay.unique_keys)

    def test_config_service_order_and_capacity_agree_with_the_sender(self):
        self.assertEqual([pipe["name"] for pipe in replay.PIPELINES], ["search-current", "search-candidate"])
        for pipe in replay.PIPELINES:
            self.assertEqual(pipe["max_seconds_to_reach_end"], replay.WINDOW)
            self.assertEqual(pipe["max_tracked_events"], replay.LIMIT)
            self.assertEqual(tuple(s["name"] for s in pipe["services"]), replay.STEPS)
            self.assertTrue(all(s["required"] for s in pipe["services"]))


if __name__ == "__main__":
    unittest.main()
