#!/bin/sh
# Run against the four-second demo configuration in this directory.
set -eu
base=http://127.0.0.1:18080
a=550e8400-e29b-41d4-a716-44665544000a
b=550e8400-e29b-41d4-a716-44665544000b
both="\"$a\",\"$b\""

check_in() {
    printf '%s %s\n' "$1" "$2"
    curl -fsS "$base/events" -H 'Content-Type: application/json' \
        -d "{\"pipeline\":\"orders\",\"service\":\"$1\",\"events\":[$2]}" >/dev/null
}

curl -fsS "$base/" >/dev/null
echo "Waiting out the four-second startup window..."
sleep 4
check_in checkout "$both"
sleep 1
check_in ledger "$both"
sleep 1
check_in receipts "\"$a\""
sleep 1
check_in receipts "\"$a\""  # a retry makes all three totals equal
echo "Waiting for expiry and the next metrics update..."
sleep 3
curl -fsS "$base/metrics" | grep -E '^nomarch_(events_.*_total|tracked_events)\{pipeline="orders"\}'
