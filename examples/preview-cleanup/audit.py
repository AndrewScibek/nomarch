"""Compare preview retirements with saved, named Kubernetes API reads."""

import argparse
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import re
from uuid import UUID


@dataclass(frozen=True)
class Finding:
    observed: bool
    old_gone: bool
    as_planned: bool
    detail: str

    @property
    def status(self):
        if not self.observed:
            return "UNKNOWN"
        return "OK" if self.as_planned else "MISMATCH"


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return data


def load(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value):
        raise ValueError("Expected a UTC timestamp ending in Z")
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")


def valid_uid(value):
    if not isinstance(value, str):
        return False
    try:
        parsed = UUID(value)
    except ValueError:
        return False
    return bool(parsed.int) and str(parsed) == value


def validate(plan, snapshot):
    if not isinstance(plan, dict) or set(plan) != {"cluster", "not_before", "previews"}:
        raise ValueError("Plan needs cluster, not_before and previews")
    if not isinstance(snapshot, dict) or set(snapshot) != {"cluster", "observed_at", "responses"}:
        raise ValueError("Snapshot needs cluster, observed_at and responses")
    cluster = plan["cluster"]
    if not isinstance(cluster, str) or not cluster.strip() or snapshot["cluster"] != cluster:
        raise ValueError("Use a plan and snapshot from the same cluster")
    observed_at = timestamp(snapshot["observed_at"])
    if observed_at < timestamp(plan["not_before"]):
        raise ValueError("The reads predate the expected state")
    targets = plan["previews"]
    if not isinstance(targets, dict) or not targets:
        raise ValueError("Plan at least one preview")
    reads = snapshot["responses"]
    if not isinstance(reads, dict) or reads.keys() - targets.keys():
        raise ValueError("Provide responses keyed by planned namespace name")
    owners = {}
    for name, spec in targets.items():
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", name):
            raise ValueError("Use valid namespace names")
        if not isinstance(spec, dict) or set(spec) != {"retire_uid", "replacement_uid"}:
            raise ValueError(f"Specify retire_uid and replacement_uid for {name}")
        for key, uid in spec.items():
            if key == "replacement_uid" and uid is None:
                continue
            if not valid_uid(uid) or uid in owners:
                raise ValueError("Expected a distinct canonical UUID for each incarnation")
            owners[uid] = name
    return owners, observed_at


def unknown(detail):
    return Finding(False, False, False, detail)


def inspect(name, spec, response, owners, observed_at):
    """Only a named core API response can establish presence or absence."""
    if not isinstance(response, dict) or not isinstance(response.get("body"), dict):
        return unknown("No usable response")
    http, body = response.get("http"), response["body"]
    if type(http) is not int or body.get("apiVersion") != "v1":
        return unknown("Unrecognized response")
    replacement = spec["replacement_uid"]
    if http == 404:
        details = body.get("details")
        if (body.get("kind") != "Status" or body.get("status") != "Failure"
                or body.get("reason") != "NotFound" or type(body.get("code")) is not int
                or body["code"] != 404
                or not isinstance(details, dict) or details.get("name") != name
                or details.get("kind") != "namespaces" or details.get("group", "") != ""):
            return unknown("Unconfirmed 404")
        return Finding(True, True, replacement is None,
                       "Name is free" if replacement is None else "Replacement is absent")
    if http != 200:
        return unknown(f"HTTP {http} cannot confirm namespace state")

    meta, status = body.get("metadata"), body.get("status")
    if (body.get("kind") != "Namespace" or not isinstance(meta, dict) or meta.get("name") != name
            or meta.get("namespace", "") != "" or not valid_uid(meta.get("uid")) or not isinstance(status, dict)
            or status.get("phase") not in ("Active", "Terminating")):
        return unknown("Incomplete or mismatched namespace")
    if "creationTimestamp" in meta:
        try:
            if timestamp(meta["creationTimestamp"]) > observed_at:
                return unknown("Creation time exceeds observation time. Check clock skew")
        except ValueError:
            return unknown("Unrecognized creation time")
    uid = meta["uid"]
    if owners.get(uid, name) != name:
        return unknown("UID belongs to another planned namespace")
    retiring = status["phase"] == "Terminating" or meta.get("deletionTimestamp") is not None
    if uid == spec["retire_uid"]:
        return Finding(True, False, False, "Old namespace is terminating" if retiring
                       else "Old namespace still active")
    if uid != replacement:
        return Finding(True, True, False, "Unexpected UID at this name")
    if retiring:
        return Finding(True, True, False, "Replacement is terminating")
    return Finding(True, True, True, "Expected replacement is active")


def audit(plan, snapshot):
    owners, observed_at = validate(plan, snapshot)
    return {name: inspect(name, spec, snapshot["responses"].get(name), owners, observed_at)
            for name, spec in plan["previews"].items()}


def exit_status(findings):
    if any(not finding.observed for finding in findings.values()):
        return 2
    return int(any(not finding.as_planned for finding in findings.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    try:
        findings = audit(load(args.plan), load(args.snapshot))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Cannot verify the snapshot: {exc}\n")
    for name, result in findings.items():
        print(f"{name:20} {result.status:8} {result.detail}")
    return exit_status(findings)


if __name__ == "__main__":
    raise SystemExit(main())
