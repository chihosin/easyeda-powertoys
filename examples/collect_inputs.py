"""Prepare native component and pin-group inputs for a flat-board collector.

The collector can load instance_paths="absolute" for root-prefixed IDs. It checks
footprint UUID and value, and groups numbered connected pads by PCB net name.
Run this example on one saved project to inspect those expected inputs.
"""

import argparse
import json
from pathlib import Path

from easyeda_powertoys import EasyEDADesign


def collect_inputs(design: EasyEDADesign):
    """Derive expected identities and pin groups from the placed schematic."""
    netlist = design.to_netlist()
    # Names can be shared by several definitions. Only follow sheet bindings.
    bindings = {}
    for definition in design.library.footprints:
        for user in definition.users:
            if user.kind == "SCH_PAGE":
                if user.source in bindings:
                    raise ValueError(f"Ambiguous footprint at {user.source}")
                bindings[user.source] = definition

    components = {}
    for part in netlist.components:
        ref = part.reference
        if not ref or ref in components or not part.instance_uuid or not part.on_board:
            raise ValueError(f"Expected a unique on-board component at {ref!r}")
        links = [bindings.get(source) for source in part.sources]
        if not links or any(f is None or f.name != part.footprint for f in links):
            raise ValueError(f"Unresolved footprint binding at {ref}")
        if len({f.uuid for f in links}) != 1:
            raise ValueError(f"Conflicting footprint bindings at {ref}")
        components[ref] = [part.value, links[0].uuid, part.instance_uuid]

    # connections() validates every pin-to-pad join, including NC, split and
    # shorted nets. Use its names for anonymous nets and aliases only. The
    # terminal membership below always comes from the logical netlist.
    physical_names = {}
    for link in design.connections():
        if not link.pads or link.pcb_net_name is None:
            raise ValueError(f"Missing physical terminal {link.terminal}")
        if link.terminal.nc:
            if link.pcb_net_name:
                raise ValueError(f"Connected NC terminal {link.terminal}")
            continue
        logical = link.net.name
        name = link.pcb_net_name
        if not name or physical_names.setdefault(logical, name) != name:
            raise ValueError(f"Missing or split PCB net for {logical}")

    nets = {}
    for net in netlist.nets:
        pins = sorted((t.designator, t.pin) for t in net.terminals if not t.nc)
        if not pins:
            # An isolated NC has a logical name but no physical net.
            if len(net.terminals) != 1 or not net.terminals[0].nc:
                raise ValueError(f"Invalid isolated net {net.name}")
            continue
        name = physical_names.get(net.name)
        if not name or name in nets or len(pins) != len(net.terminals):
            raise ValueError(f"Missing, merged or mixed NC net {net.name}")
        if not net.auto_named and name != net.name and name not in net.aliases:
            raise ValueError(f"Named net changed from {net.name} to {name}")
        nets[name] = pins
    return components, nets


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    args = parser.parse_args()
    parts, groups = collect_inputs(EasyEDADesign.from_file(args.project))
    print(
        json.dumps({"components": parts, "nets": groups}, indent=2, ensure_ascii=False)
    )
