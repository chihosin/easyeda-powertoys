#!/usr/bin/env bash
# Exercise the generated installer on a disposable HOME with the exact candidate.
set -euo pipefail
dist="$(cd "${1:?expected candidate directory}" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
export HOME="$work/home" PATH="$work/home/.local/bin:$PATH"
mkdir -p "$HOME"
cd "$work"
unset VIRTUAL_ENV PYTHONPATH
sh "$dist/install.sh" --from-dir "$dist"
easyeda-powertoys doctor --install
easyeda-powertoys feedback bug > feedback.json
grep -q local_draft feedback.json
easyeda-powertoys python -c 'import easyeda_powertoys, easyeda_cruncher, easyeda_kitherm, easyeda_openems'
easyeda-powertoys skill install
test -s "$HOME/.agents/skills/easyeda-powertoys/SKILL.md"
easyeda-powertoys uninstall --yes
test ! -L "$HOME/.local/bin/easyeda-powertoys"
test ! -L "$HOME/.agents/skills/easyeda-powertoys"
test ! -e "$HOME/.local/share/easyeda-powertoys/managed"
