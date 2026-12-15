"""Exercise the rollout example with read-only stand-ins and real curl."""

import http.server
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest


SCRIPT = Path(__file__).resolve().with_name("k8s-rollout.sh")
EVENT = "550e8400-e29b-41d4-a716-44665544000a"
VERSION_PATH = "/private/version?fixture=test-only-token"
BUILD = "fixture-build-37"
CURL = shutil.which("curl")


@unittest.skipUnless(os.name == "posix" and CURL, "requires a POSIX shell and curl")
class RolloutTest(unittest.TestCase):
    def test_check_ins_follow_read_only_verification(self):
        with tempfile.TemporaryDirectory() as scratch, socket.socket() as unavailable:
            root = Path(scratch)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            run_dir = root / "different cwd"
            run_dir.mkdir()
            temp_dir = root / "temp"
            temp_dir.mkdir()
            tools = {name: shutil.which(name) for name in ["sh", "dirname", "mktemp", "rm"]}
            if not all(tools.values()):
                self.skipTest("requires the example's shell utilities")
            for name, path in {**tools, "python3": sys.executable}.items():
                (bin_dir / name).symlink_to(Path(path).resolve())
            kubectl = bin_dir / "kubectl"
            kubectl.write_text(
                '#!/bin/sh\nprintf "kubectl\\n" >>"$TRACE"\n'
                'printf "%s\\n" "$@" >"$KUBE_ARGS"\nexit "$KUBE_EXIT"\n'
            )
            kubectl.chmod(0o700)
            curl = bin_dir / "curl"
            curl.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$@" >"$CURL_ARGS"\nexec "$REAL_CURL" "$@"\n'
            )
            curl.chmod(0o700)

            trace = root / "trace"
            requests = []
            code, body, monitor = 200, b"", 200

            class Fixture(http.server.BaseHTTPRequestHandler):
                def do_POST(self):
                    content = self.rfile.read(int(self.headers["Content-Length"]))
                    payload = json.loads(content)
                    requests.append((self.path, self.headers.get("Content-Type"), payload))
                    with trace.open("a") as steps:
                        print(payload["service"], file=steps)
                    self.send(monitor, b"{}")

                def do_GET(self):
                    with trace.open("a") as steps:
                        print("GET " + self.path, file=steps)
                    self.send(code, body)

                def send(self, status, contents):
                    self.send_response(status)
                    if status == 302:
                        self.send_header("Location", "/must-not-follow")
                    self.send_header("Content-Length", str(len(contents)))
                    self.end_headers()
                    self.wfile.write(contents)

                def log_message(self, *_):
                    pass

            with http.server.HTTPServer(("127.0.0.1", 0), Fixture) as server:
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                try:
                    origin = f"http://127.0.0.1:{server.server_port}"
                    unavailable.bind(("127.0.0.1", 0))
                    offline = f"http://127.0.0.1:{unavailable.getsockname()[1]}"
                    applied = ["applied", "kubectl"]
                    checked = [*applied, "rollout-ready", "GET " + VERSION_PATH]
                    success = [*checked, "route-verified"]
                    for label, status, reply, kube_code, monitoring, revision, want, steps in [
                        ("success", 200, (BUILD + "\n").encode(), 0, 200, "37", 0, success),
                        ("CRLF build", 200, (BUILD + "\r\n").encode(), 0, 200, "37", 0, success),
                        ("two newlines", 200, (BUILD + "\n\n").encode(), 0, 200, "37", 1, checked),
                        ("rollout failed", 200, BUILD.encode(), 7, 200, "37", 7, applied),
                        ("wrong build", 200, b"another-build", 0, 200, "37", 1, checked),
                        ("embedded NUL", 200, b"fixture-\0build-37", 0, 200, "37", 1, checked),
                        ("redirect", 302, BUILD.encode(), 0, 200, "37", 1, checked),
                        ("HTTP error", 404, BUILD.encode(), 0, 200, "37", 1, checked),
                        ("monitor rejects", 200, BUILD.encode(), 0, 503, "37", 0, success),
                        ("monitor unreachable", 200, BUILD.encode(), 0, None, "37", 0, ["kubectl", "GET " + VERSION_PATH]),
                        ("invalid revision", 200, BUILD.encode(), 0, 200, "0", 2, []),
                    ]:
                        with self.subTest(label=label):
                            code, body = status, reply
                            monitor = monitoring
                            requests.clear()
                            trace.write_text("")
                            kube_args, curl_args = root / "kube-args", root / "curl-args"
                            kube_args.unlink(missing_ok=True)
                            curl_args.unlink(missing_ok=True)
                            env = {
                                "PATH": str(bin_dir), "HOME": str(root), "TMPDIR": str(temp_dir),
                                "PYTHONDONTWRITEBYTECODE": "1", "TRACE": str(trace),
                                "KUBE_ARGS": str(kube_args), "KUBE_EXIT": str(kube_code),
                                "CURL_ARGS": str(curl_args), "REAL_CURL": CURL,
                                "KUBECONFIG": str(root / "must-not-read"),
                                "KUBE_CONTEXT": "fixture-context", "NS": "fixture-namespace", "NAME": "test-app",
                                "REVISION": revision, "VERSION_URL": origin + VERSION_PATH,
                                "EXPECTED_BUILD": BUILD, "EVENT_ID": EVENT,
                                "NOMARCH_URL": offline if monitoring is None else origin,
                            }
                            result = subprocess.run(
                                [bin_dir / "sh", SCRIPT], cwd=run_dir, env=env,
                                capture_output=True, text=True, timeout=8,
                            )
                            self.assertEqual(result.returncode, want, result.stderr)
                            self.assertEqual(trace.read_text().splitlines(), steps)
                            services = [x for x in steps if x in ("applied", "rollout-ready", "route-verified")]
                            self.assertEqual(requests, [
                                ("/events", "application/json", {"pipeline": "k8s-rollout", "service": service, "events": [EVENT]})
                                for service in services
                            ])
                            if "kubectl" in steps:
                                self.assertEqual(kube_args.read_text().splitlines(), [
                                    "--context=fixture-context", "--namespace=fixture-namespace", "rollout", "status",
                                    "deployment/test-app", "--revision=37", "--timeout=8m",
                                ])
                            else:
                                self.assertFalse(kube_args.exists())
                            if "GET " + VERSION_PATH in steps:
                                args = curl_args.read_text().splitlines()
                                self.assertEqual(args[0], "-q")
                                for flag, value in [("--proto", "=http,https"), ("--max-time", "10")]:
                                    self.assertIn(flag, args)
                                    self.assertEqual(args[args.index(flag) + 1], value)
                                self.assertEqual(args[-2:], ["--", origin + VERSION_PATH])
                            else:
                                self.assertFalse(curl_args.exists())
                            if monitoring != 200:
                                for service in ("applied", "rollout-ready", "route-verified"):
                                    self.assertIn("Nomarch missed " + service, result.stderr)
                            for private in (str(root), str(SCRIPT.parent), VERSION_PATH, BUILD, "fixture-context", "fixture-namespace"):
                                self.assertNotIn(private, result.stdout + result.stderr)
                            self.assertEqual(list(temp_dir.iterdir()), [])
                finally:
                    server.shutdown()
                    thread.join()
