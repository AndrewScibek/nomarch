#!/bin/sh
# Build isolated snapshots of both measured servers from this repository.
set -eu
if [ "$#" != 1 ]; then
    echo "usage: $0 NEW_OUTPUT_DIRECTORY" >&2
    exit 2
fi
mkdir -- "$1"
out=$(cd "$1" && pwd -P)
cd "$(git rev-parse --show-toplevel)"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
trap 'exit 1' HUP INT TERM

snapshot() {
    label=$1
    revision=$2
    dir="$tmp/$label"
    mkdir "$dir"
    git archive -o "$tmp/source.tar" "$revision" Cargo.toml Cargo.lock src
    tar -xf "$tmp/source.tar" -C "$dir"
    cargo build --manifest-path "$dir/Cargo.toml" --target-dir "$dir/target" --locked --release
    cp "$dir/target/release/nomarch" "$out/$label"
    sum=$(sha256sum < "$out/$label")
    printf '%s %s %s\n' "$label" "$revision" "${sum%% *}" >> "$out/builds.txt"
}

snapshot control 38eb321ac59caacaf7bd6467b9a4ee9e7195e84d
snapshot candidate f2d6c9de407796f6e912d2c770c764e2694abb67
cat "$out/builds.txt"
