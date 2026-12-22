"""Prepare a rerunnable two-layer board in a fresh copy of a desktop sample."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path

from easyeda_powertoys import Client

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--client", required=True, type=Path)
parser.add_argument("--sample", required=True, type=Path)
parser.add_argument("--output", required=True, type=Path)
args = parser.parse_args()
if args.sample.suffix != ".eprj2" or args.output.suffix != ".eprj2":
    parser.error("Supply a closed .eprj2 sample and a new .eprj2 output.")
with args.sample.open("rb") as src, args.output.open("xb") as dst:
    shutil.copyfileobj(src, dst)
client = Client(args.client)
session = client.open_project(args.output)["session"]
try:
    project = client.inspect_project(session)["project"]["uuid"]
    invoke = subprocess.run(
        [
            str(args.client),
            "invoke",
            "--session",
            session,
            "--args",
            json.dumps({"project": project}),
            "--code-file",
            str(Path(__file__).with_suffix(".js")),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=75,
    )
    result = json.loads(invoke.stdout)
    if invoke.returncode or result.get("ok") is not True:
        raise SystemExit(result.get("error", invoke.stderr))
    print(json.dumps({**result["value"], "source": str(args.output.resolve())}))
finally:
    client.close_project(session)
