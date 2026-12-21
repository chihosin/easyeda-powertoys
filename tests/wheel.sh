#!/usr/bin/env bash
# Run against a clean checkout with uv, Python 3.12 and Node.
set -euo pipefail
cd "$(dirname "$0")/.."
root="$(pwd -P)"
unset PYTHONPATH
export PYTHONDONTWRITEBYTECODE=1
run="${1:-$(mktemp -d)}"
mkdir -p "$run"
run="$(cd "$run"; pwd)"
uv build --no-sources --wheel --out-dir "$run/dist" .
wheel=("$run"/dist/*.whl)
test "${#wheel[@]}" = 1
shasum -a 256 "${wheel[0]}"
node --test tests/*.test.mjs
envdir="$run/none"
uv venv --python 3.12 --no-project "$envdir"
python="$envdir/bin/python"
uv pip install --no-index --python "$python" "${wheel[0]}"
uv pip check --python "$python"
uv pip freeze --python "$python" > "$run/base.txt"
(
    cd "$run"
    env -i HOME="$run" PATH="" "$python" -IB - base "$run/dist" "$root" < "$root/tests/install_probe.py"
)
uv pip install --python "$python" "easyeda-monkey[design,films,production,solid,typeface] @ file://${wheel[0]}" pytest
uv pip check --python "$python"
uv pip freeze --python "$python" > "$run/none.txt"
"$python" -IB -c 'from easyeda_monkey import candidate, design'
"$envdir/bin/easyeda_monkey" --version
for command in native-index native-display native-check native-films; do
    "$envdir/bin/easyeda_monkey" "$command" --help >/dev/null
done
"$python" -I -m pytest -c /dev/null -p no:cacheprovider -q -rs tests
