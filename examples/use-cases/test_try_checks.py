"""Predict a local replay in service order and preserve the first completion."""

import itertools
import json
import unittest

from try_checks import HERE, plan, select


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((HERE / "config.json").read_text())

    def test_signup_repeat_cannot_replace_owner_access(self):
        services = select(self.config, "tenant-onboarding")["services"]
        self.assertEqual(plan(services, {"owner-access"}, {"schema-ready"}), (
            ["workspace-created", "schema-ready", "schema-ready", "welcome-email"],
            0b1011, ["owner-access"]))
        self.assertEqual(plan(services, set(), set())[1:], (0b0111, []))

    def test_first_completion_or_expiry_for_all_small_configurations(self):
        for required in itertools.product((True, False), repeat=4):
            services = [dict(name=str(i), required=must) for i, must in enumerate(required)]
            target = sum(1 << i for i, bit in enumerate(required) if bit)
            for counts in itertools.product((0, 1, 2), repeat=4):
                skip = {str(i) for i, n in enumerate(counts) if n == 0}
                repeat = {str(i) for i, n in enumerate(counts) if n == 2}
                sends, mask, missing = plan(services, skip, repeat)
                expected = [str(i) for i, count in enumerate(counts) for _ in range(count)]
                self.assertEqual(sends, expected)
                bits = 0
                for name in expected:
                    bits |= 1 << int(name)
                    if bits & target == target:
                        break
                self.assertEqual(mask, bits)
                self.assertEqual(missing, [str(i) for i in range(4) if target & ~bits & (1 << i)])

    def test_high_bit_and_empty_plan(self):
        services = [dict(name=str(i), required=True) for i in range(32)]
        self.assertEqual(plan(services, {"0"}, {"31"})[1:], (0xfffffffe, ["0"]))
        self.assertEqual(plan(services, {"31"}, set())[1:], (0x7fffffff, ["31"]))
        self.assertEqual(plan(services, set(), set())[1:], (0xffffffff, []))
        names = [s["name"] for s in services]
        self.assertEqual(plan(services, set(names), set()), ([], 0, names))

    def test_ambiguous_pipeline_unknown_service_and_conflicting_options(self):
        with self.assertRaises(ValueError):
            select(self.config, None)
        services = select(self.config, "github-checks")["services"]
        with self.assertRaises(ValueError):
            plan(services, {"started"}, {"started"})
        with self.assertRaises(ValueError):
            plan(services, set(), {"unknown"})

    def test_replaced_settings_must_still_be_valid_in_the_original(self):
        first = self.config["pipelines"][0]
        for changes in (dict(log_completions="false"), dict(max_seconds_to_reach_end=True),
                        dict(max_seconds_to_reach_end=0), dict(max_seconds_to_reach_end=2**64),
                        dict(name="two words"), dict(services=first["services"] * 2)):
            with self.assertRaises(ValueError):
                select(dict(self.config, pipelines=[dict(first, **changes)]), None)
        with self.assertRaises(ValueError):
            select({"pipelines": [first]}, None)


if __name__ == "__main__":
    unittest.main()
