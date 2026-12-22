"""CLI for the EasyEDA Pro to KiTherm adapter."""

import argparse
import json
import sys
from pathlib import Path

from .export import export_project


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Create a KiTherm analysis copy of a saved EasyEDA Pro board."
    )
    parser.add_argument("manifest", type=Path)
    parser.add_argument(
        "--out", type=Path, required=True, help="New directory outside the project"
    )
    parser.add_argument("--board", help="Board UUID")
    parser.add_argument(
        "--solve",
        choices=("mesh", "voxel"),
        help="Also solve the new project with easyeda-kitherm[solver] (voxel requires Metal)",
    )
    parser.add_argument(
        "--check",
        type=Path,
        help="Bound native-check/2 receipt for a single-board project",
    )
    parser.add_argument(
        "--power",
        action="append",
        required=True,
        metavar="REF=W",
        help="Dissipated watts, repeat per source",
    )
    parser.add_argument(
        "--ambient-c",
        type=float,
        required=True,
        help="Ambient temperature in degrees Celsius",
    )
    parser.add_argument(
        "--h",
        type=float,
        required=True,
        help="External convection coefficient in W/(m² K)",
    )
    parser.add_argument(
        "--approximate-slots",
        action="store_true",
        help="Approximate plated slots by the smaller drill dimension and report each one",
    )
    args = parser.parse_args(argv)
    power = {}
    for pair in args.power:
        ref, _, watts = pair.partition("=")
        if not ref or ref in power:
            parser.error("Provide one power value per reference")
        try:
            power[ref] = float(watts)
        except ValueError:
            parser.error("Expected --power REF=W")
    try:
        path = export_project(
            args.manifest,
            args.out,
            power=power,
            ambient_c=args.ambient_c,
            h=args.h,
            board=args.board,
            check=args.check,
            approximate_slots=args.approximate_slots,
            solve=args.solve,
        )
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        OverflowError,
        RuntimeError,
    ) as exc:
        print(f"easyeda-kitherm: {exc}", file=sys.stderr)
        return 1
    report = path.parent / "conversion.json"
    output = {"project": str(path), "report": str(report)}
    if args.solve:
        result = json.loads(report.read_text())["solver"]["results"]
        output["results"] = str(path.parent / result)
    print(json.dumps(output))
    return 0
