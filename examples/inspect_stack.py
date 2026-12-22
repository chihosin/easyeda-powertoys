"""Measure planar net copper against a saved project and optional Pro readback."""

import argparse
import json
from pathlib import Path

from easyeda_powertoys import EasyEDADesign
from easyeda_powertoys.copper import CopperBoard
from easyeda_powertoys.measurements import layer_lengths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--net", required=True)
    parser.add_argument("--readback", type=Path)
    args = parser.parse_args()
    result = {"scope": "measurement_only", "net": args.net}
    try:
        with EasyEDADesign.from_file(args.manifest) as d:
            result.update(digest=d.version, board=d.board_uuid)
            evidence = json.loads(args.readback.read_bytes()) if args.readback else None
            copper = CopperBoard.from_project(
                d.project.source, d.board_uuid, evidence=evidence
            )
            totals = layer_lengths(copper, args.net)
            if not totals:
                raise ValueError("No explicit tracks on selected net")
            result.update(
                layers=copper.layers, planar_mm=totals, evidence=copper.evidence
            )
    except (OSError, ValueError) as error:
        result.update(error=str(error), error_type=type(error).__name__)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return int("error" in result)


if __name__ == "__main__":
    raise SystemExit(main())
