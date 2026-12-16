import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from find import EXAMPLES, ROOT, matches


def names(query, mode=None):
    return {item.name for item, _ in matches(query, mode)}


class FinderTests(unittest.TestCase):
    def test_every_application_and_incident_has_a_named_command(self):
        catalog = {item.name: item for item in EXAMPLES}
        self.assertEqual(len(catalog), len(EXAMPLES))
        for file, script in (("config", "simulate"), ("incidents", "incidents")):
            source = ROOT / "examples/use-cases" / (file + ".json")
            for pipeline in json.loads(source.read_text())["pipelines"]:
                key = pipeline["name"]
                expected = f"python3 -B examples/use-cases/{script}.py {key}"
                self.assertTrue(any(route.command.endswith(expected) for route in catalog[key].routes))

    def test_exact_names_take_priority_over_other_keywords(self):
        for item in EXAMPLES:
            self.assertEqual(names(item.name.upper()), {item.name})
        self.assertFalse(names("unrelated-query"))
        self.assertFalse(names("!!!"))
        self.assertEqual(names("C++"), {"search-upgrade"})
        self.assertFalse(names("C"))

    def test_platform_aliases_and_combined_words(self):
        self.assertEqual(names("Kubernetes"), names("k8s"))
        self.assertEqual(names("GitHub Actions"), names("gha"))
        self.assertEqual(names("CI/CD"), names("cicd"))
        self.assertEqual(names("webhooks"), names("webhook"))
        self.assertEqual(names("webhook retries"), {"webhook-delivery", "outbox"})
        self.assertIn("config-reload", names("k8s config"))
        self.assertIn("ci-shards", names("gha matrix"))
        self.assertIn("preview-cleanup", names("preview environments"))
        self.assertIn("tenant-onboarding", names("SaaS signup"))
        self.assertIn("catalog-change", names("microservices search"))

    def test_filters_exclude_unrelated_modes(self):
        self.assertEqual(names("gha", "offline"), {"ci-shards", "preview-cleanup"})
        self.assertIn("encore", names("poll", "dashboard"))
        self.assertNotIn("capacity", names("k8s", "dashboard"))
        for _, routes in matches("", "offline"):
            for route in routes:
                self.assertIn(route.needs, ("Browser", "Python 3.9+"))
                self.assertTrue(route.command.startswith(("Open docs/", "python3 -B examples/")))

    def test_named_paths_and_make_targets_exist(self):
        targets = set(re.findall(r"^([a-z-]+):", (ROOT / "Makefile").read_text(), re.M))
        for item in EXAMPLES:
            self.assertTrue(item.routes)
            for route in item.routes:
                if route.asset:
                    self.assertEqual(route.command, "Open " + route.asset)
                    continue
                for line in route.command.splitlines():
                    if line.startswith("make "):
                        self.assertIn(line[5:], targets)
                    for part in shlex.split(line):
                        if part.endswith((".json", ".py")):
                            self.assertTrue((ROOT / part).is_file(), part)

    def test_offline_pages_only_appear_when_present(self):
        page = next(r for item in EXAMPLES for r in item.routes if r.asset)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertFalse(page.available(root))
            asset = root / page.asset
            asset.parent.mkdir(parents=True)
            asset.touch()
            self.assertTrue(page.available(root))

    def test_finder_only_prints_instructions_from_any_directory(self):
        with TemporaryDirectory() as folder:
            def run(*args):
                return subprocess.run([sys.executable, "-B", ROOT / "examples/find.py", *args],
                                      cwd=folder, capture_output=True, text=True, timeout=5)
            result = run("--dashboard")
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout.count("    make demo\n"), 1)
            self.assertNotIn("cargo build", result.stdout)
            result = run("webhook", "retry")
            self.assertIn("outbox.py", result.stdout)
            self.assertIn("simulate.py webhook-delivery", result.stdout)
            result = run("--no-build", "kubernetes")
            self.assertIn("bike-map/audit.py", result.stdout)
            self.assertIn("exits 2", result.stdout)
            self.assertNotIn("make demo", result.stdout)
            self.assertEqual(run("no-such-example").returncode, 1)
            self.assertEqual(run("--dashboard", "--no-build").returncode, 2)
            self.assertFalse(any(Path(folder).iterdir()))


if __name__ == "__main__":
    unittest.main()
