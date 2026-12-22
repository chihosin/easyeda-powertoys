#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $# -ne 1 || -z "$1" || -e "$1" || -L "$1" ]]; then
    echo 'Choose a new directory for the release artifacts.' >&2
    exit 2
fi
parent="$(cd "$(dirname "$1")" && pwd)"
stage="$(mktemp -d "$parent/.easyeda-artifacts.XXXXXXXX")"
trap 'rm -rf -- "$stage"' EXIT
bash tools/build-native.sh
uv lock --check --python 3.12
uv build --no-sources --out-dir "$stage" .
uv build --no-sources --out-dir "$stage" packages/easyeda_cruncher
uv run --python 3.12 --no-project python -IB tools/artifacts.py "$stage"
cp "${CARGO_TARGET_DIR:-target}/release/easyeda-cruncher-cli" "$stage/"
if [[ -f "$stage/.gitignore" ]]; then rm "$stage/.gitignore"; fi
cp LICENSE NOTICE.md "$stage/"
cp src/py/easyeda_powertoys/fab/NOTICE.txt "$stage/NEWSTROKE.txt"
cargo metadata --locked --format-version 1 | uv run --no-project --python 3.12 python -IB tools/notices.py "$stage"
(
    cd "$stage"
    shasum -a 256 *.tar.gz *.whl easyeda-cruncher-cli LICENSE NOTICE.md NEWSTROKE.txt THIRD_PARTY.txt > SHA256SUMS
    shasum -a 256 -c SHA256SUMS
)
uv run --no-project --python 3.12 python -IB - "$stage" "$1" <<'PY'
import sys
sys.path.insert(0, "src/py")
from easyeda_powertoys.transaction import publish_directory
publish_directory(*sys.argv[1:])
PY
test ! -d "$stage"
trap - EXIT
