"""Exercise the release demo's scope checks without installing either monitor."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import release_demo as demo


TRACKER = "127.0.0.1:41001"
PROM = "127.0.0.1:41002"
GRAFANA = "127.0.0.1:41003"
REPORTS = "http://127.0.0.1:41004/#reports"


def rows():
    return [{"metric": {"pipeline": p, "instance": TRACKER}, "value": [123, "1"]}
            for p in demo.PIPELINES]


class ReleaseDemoTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)

    def test_single_scrape_target_and_unmodified_rules(self):
        demo.prometheus_config(self.work, TRACKER)
        config = json.loads((self.work / "prometheus.yml").read_text())
        self.assertEqual(set(config), {"global", "rule_files", "scrape_configs"})
        self.assertEqual(config["global"]["scrape_interval"], "1s")
        self.assertEqual(config["scrape_configs"], [
            {"job_name": "nomarch", "static_configs": [{"targets": [TRACKER]}]},
        ])
        self.assertEqual(config["rule_files"], ["alerts.yml"])
        self.assertEqual((self.work / "alerts.yml").read_bytes(),
                         (demo.HERE / "alerts.yml").read_bytes())

    def test_provisioned_dashboard_and_viewer_are_scoped_to_the_demo(self):
        settings = demo.grafana_config(self.work, PROM, GRAFANA, REPORTS)
        self.assertEqual(settings["GF_SERVER_HTTP_ADDR"], "127.0.0.1")
        self.assertEqual(settings["GF_SERVER_ROOT_URL"], "http://" + GRAFANA + "/")
        self.assertEqual(settings["GF_AUTH_ANONYMOUS_ORG_ROLE"], "Viewer")
        for key, value in settings.items():
            if key.startswith("GF_PATHS_"):
                self.assertTrue(Path(value).is_relative_to(self.work))
        provisioning = Path(settings["GF_PATHS_PROVISIONING"])
        config = json.loads((provisioning / "datasources/local.yml").read_text())
        source, = config["datasources"]
        self.assertEqual(source["url"], "http://" + PROM)
        self.assertEqual(source["uid"], demo.SOURCE)
        boards = json.loads((provisioning / "dashboards/local.yml").read_text())
        folder = Path(boards["providers"][0]["options"]["path"])
        raw = (folder / "release.json").read_text()
        board = json.loads(raw)
        self.assertNotIn("__inputs", board)
        self.assertNotIn("${DS_PROMETHEUS}", raw)
        self.assertTrue(board["panels"])
        self.assertEqual(board["links"][0]["url"], REPORTS)
        with patch.object(demo, "get", return_value={"dashboard": board}):
            self.assertTrue(demo.ready(GRAFANA, REPORTS))
            self.assertFalse(demo.ready(GRAFANA, "http://127.0.0.1:41005/#reports"))

    def test_child_settings_do_not_inherit_service_or_proxy_settings(self):
        with patch.dict(os.environ, GF_SERVER_HTTP_PORT="3000", NOMARCH_URL="invalid",
                        HTTPS_PROXY="invalid", NOMARCH_BIND="invalid"):
            env = demo.environment(self.work)
        self.assertEqual(env["HOME"], str(self.work))
        self.assertEqual(env["TMPDIR"], str(self.work))
        self.assertFalse(set(env) & {"GF_SERVER_HTTP_PORT", "NOMARCH_URL", "HTTPS_PROXY", "NOMARCH_BIND"})

    def test_health_requires_one_successful_scrape_of_this_tracker(self):
        up = rows()[0]
        with patch.object(demo, "vector", return_value=[up]) as query:
            self.assertTrue(demo.healthy(PROM, TRACKER))
            self.assertFalse(demo.healthy(PROM, "elsewhere"))
            up["value"][1] = "0"
            self.assertFalse(demo.healthy(PROM, TRACKER))
            query.return_value = rows()
            self.assertFalse(demo.healthy(PROM, TRACKER))

    def test_alerts_require_three_distinct_pipelines_on_one_instance(self):
        active = rows()
        with patch.object(demo, "vector", return_value=active) as query:
            self.assertTrue(demo.firing(PROM, TRACKER))
            self.assertIn('alertname="NomarchCheckInMissing"', query.call_args.args[1])
            self.assertIn('alertstate="firing"', query.call_args.args[1])
            self.assertFalse(demo.firing(PROM, "elsewhere"))
            active[-1] = active[0]
            self.assertFalse(demo.firing(PROM, TRACKER))
            active.pop()
            self.assertFalse(demo.firing(PROM, TRACKER))

    def test_grafana_must_see_one_loss_per_pipeline_through_its_data_source(self):
        losses = rows()
        with patch.object(demo, "get", return_value={"data": {"result": losses}}) as request:
            self.assertTrue(demo.visible(GRAFANA, TRACKER))
            address, path = request.call_args.args
            self.assertEqual(address, GRAFANA)
            self.assertIn(f"/proxy/uid/{demo.SOURCE}/", path)
            self.assertEqual(parse_qs(urlsplit(path).query)["query"],
                             ['nomarch_events_incomplete_total{job="nomarch"}'])
            losses[0]["value"][1] = "2"
            self.assertFalse(demo.visible(GRAFANA, TRACKER))

    def test_return_link_checks_board_instance_and_sample_time(self):
        url = f"http://{GRAFANA}/d/nomarch-pipelines/monitor?var-job=nomarch&var-instance={TRACKER}"
        state = {"at": 9000, "grafana": url + "&from=1000&to=9000"}
        demo.check_return_link(state, url)
        for invalid in ("", url, state["grafana"].replace(TRACKER, "elsewhere"),
                        state["grafana"].replace(GRAFANA, "elsewhere")):
            with self.subTest(invalid=invalid), self.assertRaises(RuntimeError):
                demo.check_return_link(dict(state, grafana=invalid), url)

    def test_explicit_grafana_distribution_precedes_the_path(self):
        binary = self.work / "bin/grafana"
        with patch.object(demo.shutil, "which", return_value=str(binary)):
            self.assertEqual(demo.grafana_home(None), Path("/usr/share/grafana"))
            (self.work / "conf").mkdir()
            (self.work / "conf/defaults.ini").touch()
            self.assertEqual(demo.grafana_home(None), self.work.resolve())
            other = self.work / "custom"
            self.assertEqual(demo.grafana_home(other), other.resolve())


if __name__ == "__main__":
    unittest.main()
