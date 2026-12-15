#!/bin/sh
# Run against the four-second demo configuration in this directory.
set -eu
base=http://127.0.0.1:18080
ada=550e8400-e29b-41d4-a716-44665544000a
bo=550e8400-e29b-41d4-a716-44665544000b
both="\"$ada\",\"$bo\""

check_in() {
    printf '%s %s\n' "$1" "$2"
    curl -fsS "$base/events" -H 'Content-Type: application/json' \
        -d "{\"pipeline\":\"duck-race\",\"service\":\"$1\",\"events\":[$2]}" >/dev/null
}

curl -fsS "$base/" >/dev/null
echo "Waiting out the four-second startup window..."
sleep 4
echo "Ada and Bo splash into the pond."
check_in pond "$both"
sleep 1
echo "Both ducks pass under the bridge."
check_in bridge "$both"
sleep 1
echo "Ada crosses the finish line."
check_in finish "\"$ada\""
sleep 1
echo "The finish sensor sends Ada again. Where is Bo?"
check_in finish "\"$ada\""
echo "Waiting for expiry and the next metrics update..."
sleep 3
curl -fsS "$base/metrics" | grep -E '^nomarch_(events_.*_total|tracked_events)\{pipeline="duck-race"\}'
