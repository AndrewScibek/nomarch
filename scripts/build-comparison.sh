#!/bin/sh
# Build clean source snapshots using history already in this clone.
set -eu
if [ "$#" -ne 1 ]; then
    echo "usage: $0 NEW_OUTPUT_DIRECTORY" >&2
    exit 2
fi
mkdir -- "$1"
out=$(cd "$1" && pwd -P)
cd "$(git rev-parse --show-toplevel)"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
trap 'exit 1' HUP INT TERM

build_snapshot() {
    name=$1
    revision=$(git rev-parse --verify "$2^{commit}")
    tree=$tmp/$name
    mkdir "$tree"
    git archive -o "$tmp/source.tar" "$revision" Cargo.toml Cargo.lock src
    tar -xf "$tmp/source.tar" -C "$tree"
    if [ "$name" = upstream ]; then
        # This version has a fixed all-interfaces address. Only this
        # disposable copy receives a configurable, loopback-only test bind.
        python3 - "$tree/src/main.rs" <<'PY'
from pathlib import Path
import sys
path = Path(sys.argv[1])
source = path.read_bytes()
bind = b'.bind("0.0.0.0:8080")'
if source.count(bind) != 1:
    raise SystemExit("unexpected legacy listener")
path.write_bytes(source.replace(bind, b'.bind(std::env::var("NOMARCH_BIND").unwrap())'))
PY
    fi
    cargo build --manifest-path "$tree/Cargo.toml" --target-dir "$tree/target" --release --locked
    cp "$tree/target/release/nomarch" "$out/$name"
    printf '%s %s\n' "$name" "$revision" >> "$out/revisions.txt"
    rm -rf -- "$tree"
}

build_snapshot upstream 9d4a6b055f59a6bdd6d834aa227e3c7c0713616d
build_snapshot master 83d0e54317a0f3df71b27df53ed4685046217bba
# The intermediate build may be absent from a clone after a squash merge.
previous=2789bc73044b210e7224cbbceb99cbadd11dc587
if git cat-file -e "$previous^{commit}" 2>/dev/null; then
    build_snapshot start "$previous"
fi
build_snapshot optimized HEAD
cat "$out/revisions.txt"
