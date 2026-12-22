#!/usr/bin/env bash
set -euo pipefail
unset PYTHONPATH
export PYTHONDONTWRITEBYTECODE=1
package="$(cd "$(dirname "$0")/.."; pwd)"
sdk="$(cd "${1:-$package/../..}"; pwd -P)"
run="${2:-$(mktemp -d)}"
mkdir -p "$run"
run="$(cd "$run"; pwd)"
uv build --no-sources --wheel --out-dir "$run/dist" "$sdk"
uv build --no-sources --wheel --out-dir "$run/dist" "$package"
cd "$run"
uv venv --python 3.12 --no-project env
py="$run/env/bin/python"
shasum -a 256 dist/*.whl
uv pip install --no-index --python "$py" dist/easyeda_powertoys-*.whl
uv pip check --python "$py"
env -i HOME="$run" PATH="" "$py" -IB - base "$run/dist" "$sdk" "$package" < "$sdk/tests/install_probe.py"
uv pip install --python "$py" dist/easyeda_cruncher-*.whl dist/easyeda_powertoys-*.whl
uv pip check --python "$py"
env -i HOME="$run" PATH="" "$py" -IB - workflow "$run/dist" "$sdk" "$package" < "$sdk/tests/install_probe.py"
uv pip install --python "$py" pytest
uv pip check --python "$py"
uv pip freeze --python "$py" > versions.txt
PATH="" "$py" -IB -m pytest -c /dev/null -p no:cacheprovider -q -rs "$package/tests"
