#!/usr/bin/env bash
# Install only the four selected wheels, with third-party constraints from uv.lock.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
dist="$(cd "${1:?expected release directory}" && pwd)"
work="$(mktemp -d "${TMPDIR:-/tmp}/easyeda-install.XXXXXXXX")"
trap 'rm -rf -- "$work"' EXIT
unset PYTHONPATH
cd "$root"
uv export --locked --python 3.12 --all-packages --all-extras --no-emit-workspace \
    --no-hashes --no-header --no-annotate > "$work/versions.txt"
cd "$work"
uv venv --no-project --python 3.12 env
sdk=("$dist"/easyeda_powertoys-*.whl)
workflow=("$dist"/easyeda_cruncher-*.whl)
em=("$dist"/easyeda_openems-*.whl)
thermal=("$dist"/easyeda_kitherm-*.whl)
[[ ${#em[@]} == 1 && ${#sdk[@]} == 1 && ${#workflow[@]} == 1 && ${#thermal[@]} == 1 ]]
uv pip install --python env/bin/python --no-index "${sdk[0]}"
env/bin/easyeda-powertoys --version
env/bin/python -IB -c 'from easyeda_powertoys import skill_path; from pathlib import Path; assert Path(skill_path()).is_file()'
uv pip install --python env/bin/python --constraint versions.txt \
    "${sdk[0]}[design,solid,films,typeface]" "${workflow[0]}" "${thermal[0]}[solver]" "${em[0]}"
uv pip check --python env/bin/python
env/bin/ecr version
env/bin/easyeda-kitherm --help
env/bin/easyeda-openems coupon --out demo
env/bin/easyeda-openems prepare --path demo/source/line.eprj3 --board b --settings demo/settings.json --out case
test -s case/case.json
env/bin/python -IB "$root/examples/check_led.py"
env/bin/python -IB - <<'PY'
from importlib.metadata import version
from easyeda_powertoys.layout_rules import LayoutRules
from easyeda_kitherm import export_project
import gmsh, scipy
assert version("easyeda-powertoys") == version("easyeda-cruncher")
print("Thermal", version("easyeda-kitherm"), "Gmsh", gmsh.__version__, "SciPy", scipy.__version__)
PY
