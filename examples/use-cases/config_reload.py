"""Probe each running poster service after a simulated ConfigMap change."""

from pathlib import Path
from tempfile import TemporaryDirectory
import uuid

from loopback import download_server, fetch
from report import report


def publish(path, title):
    # Replace a whole file while the application is running.
    temp = path.with_suffix(".new")
    temp.write_bytes(title)
    temp.replace(path)


def probe(path, desired, project, reload):
    # The HTTP handler serves the last title the application loaded into memory.
    memory = {"health": b"ok", "poster": path.read_bytes()}
    with download_server(memory, {"/ready": "health", "/now-showing": "poster"}, "text/plain") as port:
        if project:
            publish(path, desired)
        if reload:
            memory["poster"] = path.read_bytes()
        ready = fetch(port, "/ready") == b"ok"
        mounted = path.read_bytes()
        served = fetch(port, "/now-showing")
    return ready, mounted, served


def exercise(origin, fixed):
    """Three Pods are ready. Only one poster service shows the new film."""
    pods = {name: str(uuid.uuid4()) for name in ("poster-a", "poster-b", "poster-c")}
    desired = b"Moonrise"
    evidence = {}
    with TemporaryDirectory() as work:
        for name in pods:
            publish(Path(work) / name, b"Sunset")
        report(origin, "config-reload", "targeted", list(pods.values()))
        for name, event in pods.items():
            ready, mounted, served = probe(
                Path(work) / name, desired,
                project=fixed or name != "poster-b",
                reload=fixed or name != "poster-c",
            )
            if ready:
                report(origin, "config-reload", "ready", [event])
            if mounted == desired:
                report(origin, "config-reload", "file-current", [event])
            if served == desired:
                report(origin, "config-reload", "process-current", [event])
            title = served.decode() if served is not None else "no response"
            evidence[name] = (event, f"ready {ready} · file {mounted.decode()} · serving {title}")
    return evidence
