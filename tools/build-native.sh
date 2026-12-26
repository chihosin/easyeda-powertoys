#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source tools/native-flags.sh
cargo build --locked --release --bin easyeda-cruncher-cli "$@"
