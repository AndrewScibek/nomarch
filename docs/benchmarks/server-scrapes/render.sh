#!/bin/sh
# Measure the pipeline part of the response in a temporary test checkout.
set -eu
cd "$(git rev-parse --show-toplevel)"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
trap 'exit 1' HUP INT TERM

git archive -o "$tmp/source.tar" f2d6c9de407796f6e912d2c770c764e2694abb67 Cargo.toml Cargo.lock src
tar -xf "$tmp/source.tar" -C "$tmp"
cat docs/benchmarks/server-scrapes/render.rs >> "$tmp/src/metrics/tests.rs"
export NOMARCH_RENDER_CSV="$tmp/render.csv"
cargo test --release --locked --manifest-path "$tmp/Cargo.toml" \
    metrics::tests::compare_series -- --exact --ignored >&2
cat "$NOMARCH_RENDER_CSV"
