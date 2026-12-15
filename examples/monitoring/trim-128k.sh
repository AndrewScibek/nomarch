#!/bin/sh
# Experimental second executable for scripts/compare.py on glibc Linux.
# Keep the runner's config.json and bind address. Change only this process.
set -eu
root=$(CDPATH= cd "$(dirname "$0")/../.." && pwd)
export NOMARCH_BIND="${NOMARCH_BIND:-127.0.0.1:0}"
export MALLOC_TRIM_THRESHOLD_=131072
exec "${NOMARCH_BINARY:-$root/../nomarch/target/release/nomarch}" "$@"
