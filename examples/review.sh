#!/usr/bin/env bash
set -euo pipefail
if [[ $# -ne 2 || -z "$2" ]]; then
    echo 'Usage: bash examples/review.sh PROJECT.eprj3 NEW_DIRECTORY' >&2
    exit 2
fi
if [[ -e "$2" || -L "$2" ]]; then
    echo 'Choose a new output directory.' >&2
    exit 1
fi
ecr design --path "$1" --out "$2"
