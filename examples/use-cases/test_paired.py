"""Keep paired replay evidence complete and identify reports by event and pipeline."""

import unittest
from unittest.mock import patch

import paired


class PairTests(unittest.TestCase):
    def setUp(self):
        self.config = {"pipelines": [
            {"name": "job", "max_tracked_events": 1,
             "services": [{"name": k, "required": True} for k in ("start", "pass")]},
            {"name": "probe", "max_tracked_events": 1,
             "services": [{"name": k, "required": True} for k in ("start", "read", "match")]},
        ]}
        self.cases = {"A": {"job": {"start", "pass"}, "probe": {"start"}}}

    def test_one_id_with_different_required_steps_and_masks(self):
        order = paired.layout(self.config, self.cases)
        rows = list(paired.expected_rows(order, self.cases, {"A": "event"}))
        self.assertEqual(rows, [
            ("event", "job", f"{3:#034b}", True, []),
            ("event", "probe", f"{1:#034b}", False, ["read", "match"]),
        ])
        self.assertEqual(paired.log_line(*rows[-1]),
                         f'event id event did not complete pipeline "probe" : {1:#034b} missing ["read", "match"]')

    def test_both_pipelines_must_report_configured_steps(self):
        for cases in ({}, {"A": {"job": {"start"}}}, {"A": {"job": {"pass"}, "probe": set()}},
                      {"A": {"job": {"start"}, "probe": {"unknown"}}}, {**self.cases, "B": self.cases["A"]}):
            with self.subTest(cases=cases), self.assertRaises(ValueError):
                paired.layout(self.config, cases)
        pipe = self.config["pipelines"][0]
        pipe["log_completions"] = False
        with self.assertRaises(ValueError):
            paired.layout(self.config, self.cases)
        pipe["log_completions"] = True
        pipe["services"][0]["required"] = False
        with self.assertRaises(ValueError):
            paired.layout(self.config, self.cases)

    def test_partial_or_misattributed_lookup_fails_verification(self):
        state = dict(demo=False, gaps=[], log=dict(count=0, partial=False))
        expected = [("first", name, f"{1:#034b}", True, []) for name in ("job", "probe")]
        rows = [dict(id=event, pipeline=p, mask=m, completed=c, missing=names)
                for event, p, m, c, names in expected]
        with patch.object(paired, "sample", return_value=state), patch.object(paired, "get") as get:
            get.return_value = dict(rows=rows, limited=False)
            paired.verify_ui("test", expected)
            for invalid in (dict(rows=rows, limited=True), dict(rows=rows[:1], limited=False),
                            dict(rows=rows[:1] * 2, limited=False),
                            dict(rows=[rows[0], dict(rows[1], id="other")], limited=False)):
                get.return_value = invalid
                with self.assertRaises(RuntimeError):
                    paired.verify_ui("test", expected)


if __name__ == "__main__":
    unittest.main()
