#!/usr/bin/env bash
# Run locally from any directory, or on a clean CI runner.
set -euo pipefail
cd "$(dirname "$0")/.."
root="$PWD"
work="$(mktemp -d "${TMPDIR:-/tmp}/easyeda-qualification.XXXXXXXX")"
work="$(cd "$work" && pwd)"
echo "Qualification results in $work"
unset PYTHONPATH
export PYTHONDONTWRITEBYTECODE=1 CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-1}" RUST_TEST_THREADS=1
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$root/target}"
uv lock --check --python 3.12
uv export --locked --python 3.12 --all-packages --all-extras --no-emit-workspace \
    --no-hashes --no-header --no-annotate > "$work/versions.txt"
export UV_CONSTRAINT="$work/versions.txt"
uvx --from ruff==0.17.7 ruff check --no-cache src/py examples tests packages/easyeda_{cruncher,kitherm,openems}/{src,tests} tools
uv run --no-project --python 3.12 python -IB -m unittest discover -s tools -p 'test_release.py'
(
    cd src/tsp
    npm ci --ignore-scripts --no-audit --no-fund
    npm run check:contracts
)
check_native() (
    source tools/native-flags.sh
    cargo fmt --all -- --check
    cargo clippy --locked --workspace --all-targets -- -D warnings
    cargo test --locked --release --workspace
    cargo build --locked --release --workspace --examples
    cargo build --locked --release --bin easyeda-cruncher-cli
)

# The wheel tests do not use the native CLI. Join before the parity checks.
native_pid=
if [[ "$CARGO_BUILD_JOBS" != 1 ]]; then
    check_native > "$work/native.log" 2>&1 &
    native_pid=$!
    trap 'wait "$native_pid" || true; cat "$work/native.log"' EXIT
fi
bash tests/wheel.sh "$work/sdk"
bash packages/easyeda_cruncher/tests/wheel.sh "$root" "$work/workflow"
py="$work/workflow/env/bin/python"
uv pip install --python "$py" -r contracts/requirements.txt gerbonara==1.6.3
uv pip check --python "$py"
"$py" -IB -m pytest -c /dev/null -p no:cacheprovider -q contracts/test_index.py
if [[ -n "${native_pid:-}" ]]; then
    wait "$native_pid"
    trap - EXIT
    cat "$work/native.log"
else
    check_native
fi
export ECR_NATIVE="$CARGO_TARGET_DIR/release/easyeda-cruncher-cli"
"$py" -IB -m pytest -c /dev/null -p no:cacheprovider -q packages/easyeda_cruncher/tests/product_parity.py
"$py" -IB tests/native_parity.py "$ECR_NATIVE" "$@"
uv build --no-sources --out-dir "$work/dist" .
uv build --no-sources --out-dir "$work/dist" packages/easyeda_cruncher
uv build --no-sources --out-dir "$work/thermal" packages/easyeda_kitherm
uv build --no-sources --out-dir "$work/openems" packages/easyeda_openems
"$py" -IB tools/artifacts.py "$work/dist" "$work/thermal" "$work/openems"
uv venv --no-project --python 3.12 "$work/openems/env"
em="$work/openems/env/bin/python"
uv pip install --python "$em" "$work/dist"/easyeda_powertoys-*.whl "$work/openems"/*.whl pytest
uv pip check --python "$em"
"$em" -IB -c 'from importlib.util import find_spec; assert not any(find_spec(n) for n in ("openEMS","CSXCAD","easyeda_kitherm"))'
"$em" -IB -m pytest -c /dev/null -q -p no:cacheprovider packages/easyeda_openems/tests
export EASYEDA_OPENEMS_BIN="$work/openems/env/bin/easyeda-openems"
echo "Verified packages in $work/dist, $work/thermal and $work/openems"
uv venv --no-project --python 3.12 "$work/thermal/env"
thermal="$work/thermal/env/bin/python"
uv pip install --python "$thermal" "$work/dist"/easyeda_powertoys-*.whl "$work/thermal"/*.whl pytest
uv pip check --python "$thermal"
"$thermal" -IB -c 'from importlib.util import find_spec; assert all(find_spec(n) is None for n in ("kitherm", "scipy", "gmsh"))'
"$thermal" -IB -m pytest -c /dev/null -q -p no:cacheprovider packages/easyeda_kitherm/tests
wheel=("$work/thermal"/easyeda_kitherm-*.whl)
uv pip install --python "$thermal" "${wheel[0]}[solver]"
uv pip check --python "$thermal"
"$thermal" -IB -c 'import scipy, gmsh; from importlib.util import find_spec; assert find_spec("kitherm") is None'
"$thermal" -IB -m pytest -c /dev/null -q -p no:cacheprovider packages/easyeda_kitherm/tests -k test_mesh_install
EASYEDA_KITHERM_BIN="$work/thermal/env/bin/easyeda-kitherm" "$py" -IB tools/check_docs.py
echo "External project qualification requires a separate pinned evidence inventory."
if [[ -n "${EASYEDA_EVIDENCE_INDEX:-}" ]]; then
    "$py" -IB tests/sdk_parity/qualification.py "$EASYEDA_EVIDENCE_INDEX" \
        "${EASYEDA_EVIDENCE_ROOT:?missing evidence root}" \
        "${EASYEDA_REFERENCE_ROOT:?missing reference root}" \
        --sha256 "${EASYEDA_EVIDENCE_SHA256:?missing independent inventory digest}"
fi
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    printf 'qualified=%s\n' "$work" >> "$GITHUB_OUTPUT"
fi
