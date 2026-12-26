#!/usr/bin/env bash
# Exercise the generated installer on a disposable HOME with the exact candidate.
set -euo pipefail
dist="$(cd "${1:?expected candidate directory}" && pwd)"
tools="$(cd "$(dirname "$0")" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
export HOME="$work/home" PATH="$work/home/.local/bin:$PATH"
mkdir -p "$HOME"
cd "$work"
unset VIRTUAL_ENV PYTHONPATH
if [[ -n "${EPT_TEST_MAIN_SHA:-}" ]]; then
    sh "$dist/install.sh" --channel main
    easyeda-powertoys status > fresh.json
    grep -q "$EPT_TEST_MAIN_SHA" fresh.json
    sh "$dist/install.sh" --version 0.5.3
    easyeda-powertoys upgrade --from-dir "$dist"
else
    sh "$dist/install.sh" --from-dir "$dist"
fi
easyeda-powertoys doctor --install
easyeda-powertoys feedback bug > feedback.json
grep -q local_draft feedback.json
easyeda-powertoys python -c 'import easyeda_powertoys, easyeda_cruncher, easyeda_kitherm, easyeda_openems'
easyeda-powertoys skill install
test -s "$HOME/.agents/skills/easyeda-powertoys/SKILL.md"
if [[ ! -f "$dist/manifest.json" ]]; then
    EPT_TEST_HOME="$HOME" easyeda-powertoys python -IB "$tools/verify_channels.py" "$dist"
fi
easyeda-powertoys uninstall --yes
test ! -L "$HOME/.local/bin/easyeda-powertoys"
test ! -L "$HOME/.agents/skills/easyeda-powertoys"
test ! -e "$HOME/.local/share/easyeda-powertoys/managed"
