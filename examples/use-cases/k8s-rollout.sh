#!/bin/sh
# Run after a deployment tool accepts this change and resolves its revision.
# This example observes the rollout and reads a plain-text build ID.
set -eu

: "${KUBE_CONTEXT:?Set the target kubectl context}"
: "${NS:?Set the namespace}" "${NAME:?Set the Deployment name}"
: "${REVISION:?Set the revision for this deployment attempt}"
: "${VERSION_URL:?Set the application version endpoint}"
: "${EXPECTED_BUILD:?Set the expected build ID}"
: "${EVENT_ID:?Set a UUID for this deployment attempt}"
case "$REVISION" in
    0*|*[!0-9]*) echo "Expected a positive decimal revision" >&2; exit 2 ;;
esac

here=$(CDPATH='' cd "$(dirname "$0")" && pwd)
check_in() {
    python3 "$here/report.py" k8s-rollout "$1" "$EVENT_ID" ||
        echo "Nomarch missed $1" >&2
}

check_in applied
kubectl --context="$KUBE_CONTEXT" --namespace="$NS" rollout status \
    "deployment/$NAME" --revision="$REVISION" --timeout=8m
check_in rollout-ready

body=$(mktemp)
trap 'rm -f "$body"' EXIT
status=$(curl -q -sS --proto '=http,https' --max-time 10 \
    --globoff --output "$body" --write-out '%{http_code}' -- "$VERSION_URL")
# Shell command substitution can silently drop NUL bytes and newlines.
# Compare the actual response with one build ID and an optional line ending.
matches_build() {
    python3 -c '
import os
import sys
expected = os.fsencode(os.environ["EXPECTED_BUILD"])
actual = sys.stdin.buffer.read(len(expected) + 3)
sys.exit(actual not in (expected, expected + b"\n", expected + b"\r\n"))
' < "$body"
}
if [ "$status" != 200 ] || ! matches_build; then
    echo "The application route did not confirm the expected build" >&2
    exit 1
fi
check_in route-verified
