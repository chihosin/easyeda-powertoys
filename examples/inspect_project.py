"""Read a saved project or print all source locations for one selected net."""

import argparse
import json
from pathlib import Path

from easyeda_powertoys import EasyEDADesign, Project
from easyeda_powertoys.native_cli import native_index


def connections(design: EasyEDADesign, name: str):
    """Show all occurrences of one logical net, keeping repeated pad numbers."""
    net = design.get_net(name)
    if net is None:
        raise ValueError(f"Unknown schematic net {name}")
    return [
        {
            "instance": link.occurrence.sheet_instance_path,
            "reference": link.terminal.designator,
            "pin": link.terminal.pin,
            "logical_net": net.name,
            "board_net": link.pcb_net_name,
            "pads": [
                {
                    "id": pad.local_id,
                    "number": pad.number,
                    "center_mm": pad.center,
                    "shape": pad.shape.value,
                    "layer_ids": pad.layer_ids,
                }
                for pad in link.pads
            ],
            "assigned_routes": [route.uuid for route in link.routes],
        }
        for link in design.connections()
        if link.net is net
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--board", help="Board UUID")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--net", help="Exact saved net name")
    mode.add_argument(
        "--connections", help="Schematic net or alias to match against board pads"
    )
    args = parser.parse_args()
    try:
        if args.connections is not None:
            with EasyEDADesign.from_file(args.manifest, board=args.board) as design:
                result = connections(design, args.connections)
        else:
            result = native_index(
                Project.read(args.manifest), board=args.board, net=args.net
            )
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
