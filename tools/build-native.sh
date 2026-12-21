#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Use Cargo's unit separator so a checkout path may contain spaces.
flags=()
if [[ -n "${CARGO_ENCODED_RUSTFLAGS:-}" ]]; then
    flags+=("$CARGO_ENCODED_RUSTFLAGS")
elif [[ -n "${RUSTFLAGS:-}" ]]; then
    read -ra flags <<< "$RUSTFLAGS"
fi
flags+=("--remap-path-prefix=$HOME=/builder"
       "--remap-path-prefix=$(rustc --print sysroot)=/rust"
       "--remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}=/cargo"
       "--remap-path-prefix=$(pwd -P)=/src"
       "--remap-path-prefix=${CARGO_TARGET_DIR:-$(pwd -P)/target}=/build")
export CARGO_ENCODED_RUSTFLAGS
printf -v CARGO_ENCODED_RUSTFLAGS '%s\x1f' "${flags[@]}"
CARGO_ENCODED_RUSTFLAGS="${CARGO_ENCODED_RUSTFLAGS%?}"
cargo build --locked --release --bin easyeda-cruncher-cli "$@"
