"""See four release attempts in an isolated Grafana, Prometheus and Nomarch UI."""

import argparse
from contextlib import contextmanager, ExitStack
from http.client import HTTPException
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import parse_qs, urlencode, urlsplit


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "ui/checks"), str(ROOT / "examples/use-cases")]
from live import DashboardError, LOCAL, get, listener, sample, terminate
from release import verify as verify_reports
import release_path as release


SOURCE = "nomarch-release"
DASHBOARD = "nomarch-pipelines"
PIPELINES = (release.CHECKS, release.PACKAGE, release.ROLLOUT)


def free_address():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"127.0.0.1:{sock.getsockname()[1]}"


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content))


def prometheus_config(directory, tracker):
    # JSON is valid YAML. No Alertmanager, remote storage or discovery configuration.
    shutil.copyfile(HERE / "alerts.yml", directory / "alerts.yml")
    write(directory / "prometheus.yml", {
        "global": {"scrape_interval": "1s", "scrape_timeout": "1s"},
        "rule_files": ["alerts.yml"],
        "scrape_configs": [{"job_name": "nomarch", "static_configs": [{"targets": [tracker]}]}],
    })


def grafana_config(directory, prometheus, grafana, reports):
    provisioning = directory / "provisioning"
    for subdir in ("plugins", "alerting", "access-control"):
        (provisioning / subdir).mkdir(parents=True)
    write(provisioning / "datasources/local.yml", {
        "apiVersion": 1,
        "datasources": [{"name": "Release example", "uid": SOURCE, "type": "prometheus",
                         "access": "proxy", "isDefault": True, "editable": False,
                         "url": "http://" + prometheus, "jsonData": {"timeInterval": "1s"}}],
    })
    boards = directory / "dashboards"
    write(provisioning / "dashboards/local.yml", {
        "apiVersion": 1,
        "providers": [{"name": "Nomarch", "type": "file", "allowUiUpdates": False,
                       "options": {"path": str(boards)}}],
    })
    raw = (HERE / "nomarch.json").read_text()
    dashboard = json.loads(raw.replace("${DS_PROMETHEUS}", SOURCE))
    dashboard.pop("__inputs")
    dashboard["refresh"] = ""  # The demo links to the actual incident interval.
    dashboard["links"] = [{"type": "link", "title": "Inspect in Nomarch", "url": reports,
                           "targetBlank": True, "includeVars": False, "keepTime": False}]
    write(boards / "release.json", dashboard)
    # Force a separate config and database even when Grafana is already installed.
    (directory / "grafana.ini").write_text("[server]\nprotocol = http\n")
    return {
        "GF_PATHS_DATA": str(directory / "data"), "GF_PATHS_LOGS": str(directory / "logs"),
        "GF_PATHS_PLUGINS": str(directory / "plugins"), "GF_PATHS_PROVISIONING": str(provisioning),
        "GF_SERVER_HTTP_ADDR": "127.0.0.1", "GF_SERVER_HTTP_PORT": grafana.split(":")[1],
        "GF_SERVER_ROOT_URL": "http://" + grafana + "/",
        "GF_AUTH_ANONYMOUS_ENABLED": "true", "GF_AUTH_ANONYMOUS_ORG_ROLE": "Viewer",
        "GF_USERS_ALLOW_SIGN_UP": "false", "GF_AUTH_BASIC_ENABLED": "false",
        "GF_SECURITY_DISABLE_INITIAL_ADMIN_CREATION": "true", "GF_AUTH_DISABLE_LOGIN_FORM": "true",
        "GF_ANALYTICS_REPORTING_ENABLED": "false", "GF_ANALYTICS_CHECK_FOR_UPDATES": "false",
        "GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES": "false", "GF_NEWS_NEWS_FEED_ENABLED": "false",
        "GF_PLUGINS_PREINSTALL_DISABLED": "true", "GF_PLUGINS_PUBLIC_KEY_RETRIEVAL_DISABLED": "true",
    }


def environment(directory):
    # Inherit no GF_* settings, proxies, credentials or paths to existing services.
    return {"PATH": os.defpath, "HOME": str(directory), "TMPDIR": str(directory),
            "LANG": "C.UTF-8", "GOMAXPROCS": "2"}


@contextmanager
def process(command, directory, extra=None):
    env = environment(directory)
    env.update(extra or {})
    log = directory / (command[0].name + ".log")
    with log.open("wb") as output:
        child = subprocess.Popen(command, cwd=directory, start_new_session=True, env=env,
                                 stdout=output, stderr=subprocess.STDOUT)
        try:
            yield child
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


def wait_for(child, what, check, seconds=35):
    deadline = time.monotonic() + seconds
    error = None
    while child.poll() is None and time.monotonic() < deadline:
        try:
            if check():
                return
        except (DashboardError, HTTPException, OSError, ValueError) as problem:
            error = problem
        time.sleep(0.25)
    if child.poll() is not None:
        raise RuntimeError(f"{child.args[0].name} exited with status {child.returncode} during {what}")
    raise RuntimeError(f"Timed out waiting for {what}") from error


def vector(address, query):
    path = "/api/v1/query?" + urlencode({"query": query})
    data = get(address, path)
    if data.get("status") != "success":
        raise ValueError("Prometheus query failed")
    return data["data"]["result"]


def healthy(prometheus, tracker):
    result = vector(prometheus, 'up{job="nomarch"}')
    return (len(result) == 1 and result[0]["metric"].get("instance") == tracker
            and result[0]["value"][1] == "1")


def ready(grafana, reports):
    dashboard = get(grafana, "/api/dashboards/uid/" + DASHBOARD)["dashboard"]
    return (dashboard.get("uid") == DASHBOARD and bool(dashboard.get("panels"))
            and any(link.get("url") == reports for link in dashboard.get("links", [])))


def firing(prometheus, tracker):
    query = 'ALERTS{job="nomarch",alertname="NomarchCheckInMissing",alertstate="firing"}'
    active = vector(prometheus, query)
    return (len(active) == len(PIPELINES)
            and {row["metric"]["pipeline"] for row in active} == set(PIPELINES)
            and all(row["metric"]["instance"] == tracker for row in active))


def check_return_link(state, board):
    actual = urlsplit(state.get("grafana", ""))
    target = urlsplit(board)
    query = parse_qs(actual.query)
    if (actual[:3] != target[:3]
            or any(query.get(k) != v for k, v in parse_qs(target.query).items())
            or query.get("to") != [str(state["at"])]):
        raise RuntimeError("Nomarch UI did not link back to this dashboard and instance")


def visible(grafana, tracker):
    # Query through the dashboard's provisioned data source, not a second scrape target.
    path = "/api/datasources/proxy/uid/" + SOURCE + "/api/v1/query?"
    query = 'nomarch_events_incomplete_total{job="nomarch"}'
    results = get(grafana, path + urlencode({"query": query}))["data"]["result"]
    return (len(results) == len(PIPELINES)
            and {row["metric"]["pipeline"] for row in results} == set(PIPELINES)
            and all(row["metric"]["instance"] == tracker and row["value"][1] == "1"
                    for row in results))


def run(directory, home, prometheus_bin, keep_open):
    config = directory / "config.json"
    log = directory / "nomarch.log"
    write(config, release.configuration())
    with ExitStack() as stack:
        env = environment(directory)
        server, tracker = stack.enter_context(listener([release.DEFAULT_BINARY], log, environment=env))
        prometheus_config(directory, tracker)
        prometheus = free_address()
        ps = stack.enter_context(process([
            prometheus_bin, "--config.file=prometheus.yml", "--storage.tsdb.path=metrics",
            "--storage.tsdb.retention.time=1h", "--web.listen-address=" + prometheus,
        ], directory))
        wait_for(ps, "the first successful scrape", lambda: healthy(prometheus, tracker))

        grafana = free_address()
        board = "http://" + grafana + "/d/" + DASHBOARD + "/nomarch-pipeline-monitor?"
        board += urlencode({"var-job": "nomarch", "var-instance": tracker})
        ui, address = stack.enter_context(listener([
            ROOT / "ui/nomarch-ui", "-listen", LOCAL, "-nomarch", "http://" + tracker,
            "-interval", "2s", "-config", config, "-reports", log, "-lookup", "-grafana", board,
        ], directory / "ui.log", environment=env))
        reports = "http://" + address + "/#reports"
        settings = grafana_config(directory, prometheus, grafana, reports)
        gs = stack.enter_context(process([
            home / "bin/grafana", "server", "--homepath=" + str(home),
            "--config=" + str(directory / "grafana.ini"),
        ], directory, settings))
        wait_for(gs, "the provisioned dashboard", lambda: ready(grafana, reports))
        sample(address, 0)
        time.sleep(release.WINDOW + 0.1)
        start = int(time.time() * 1000) - 3000
        attempts = []
        # Separate the peaks on Grafana's one-second scrape interval.
        for number, event in enumerate(release.iter_attempts("http://" + tracker, delay=5), 1):
            attempts.append(event)
            print(f"Replayed {number}/4", flush=True)

        expected = release.expected_reports(attempts)
        state = verify_reports(address, attempts, expected)
        if sorted(release.report_lines(log)) != sorted(expected):
            raise RuntimeError("The release log differs from the nine expected outcomes")
        check_return_link(state, board)
        wait_for(ps, "three firing release alerts", lambda: firing(prometheus, tracker))
        wait_for(gs, "three losses through Grafana", lambda: visible(grafana, tracker))
        end = int(time.time() * 1000)
        print("Verified 4 attempts, 9 reports and 3 firing NomarchCheckInMissing alerts.", flush=True)
        if not keep_open:
            return
        print(f"Grafana      {board}&from={start}&to={end}")
        print(f"Nomarch UI   {reports}")
        print(f"Prometheus   http://{prometheus}/alerts")
        print("Press Ctrl+C to stop all four processes and remove the example data.", flush=True)
        try:
            while all(p.poll() is None for p in (server, ui, ps, gs)):
                time.sleep(0.5)
        except KeyboardInterrupt:
            return
        raise RuntimeError("An example process stopped early")


def grafana_home(requested):
    if requested is not None:
        return requested.resolve()
    binary = shutil.which("grafana")
    if binary:
        home = Path(binary).resolve().parents[1]
        if (home / "conf/defaults.ini").is_file():
            return home
    return Path("/usr/share/grafana")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grafana-home", type=Path, default=os.environ.get("GRAFANA_HOME"),
                        help="Grafana distribution containing bin/grafana and conf/defaults.ini")
    parser.add_argument("--prometheus", default=os.environ.get("PROMETHEUS", "prometheus"),
                        help="path to the Prometheus executable")
    parser.add_argument("--keep-open", action="store_true", help="keep the verified demo open until Ctrl+C")
    args = parser.parse_args()
    prometheus = shutil.which(args.prometheus)
    if not prometheus:
        parser.error("install Prometheus or pass --prometheus /path/to/prometheus")
    home = grafana_home(args.grafana_home)
    if not (home / "conf/defaults.ini").is_file() or not os.access(home / "bin/grafana", os.X_OK):
        parser.error("set GRAFANA_HOME or pass --grafana-home with a Grafana distribution")
    if not release.DEFAULT_BINARY.is_file() or not (ROOT / "ui/nomarch-ui").is_file():
        parser.error("run make build at the repository root first")
    print("Starting a temporary release example on loopback...", flush=True)
    try:
        with TemporaryDirectory() as directory:
            run(Path(directory).resolve(), home, Path(prometheus).resolve(), args.keep_open)
    except KeyboardInterrupt:
        parser.exit(130, "Stopped before verification finished.\n")
    except (OSError, RuntimeError, HTTPException, ValueError) as error:
        parser.exit(1, f"Release example failed: {error}\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
