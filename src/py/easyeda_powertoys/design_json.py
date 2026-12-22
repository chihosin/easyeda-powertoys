"""EasyEDA-native design reports. Coordinates use the source document frame.

Adapted from kicad_design_json.py, c85d679c8de4bbba2abe9d966185f7d45cc93556.
Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from dataclasses import asdict

from .netlist import EasyEDANetlist


class EasyEDACompiledSchematicGraph(dict):
    """Native logical groups, including source IDs and unresolved bus membership."""

    def to_json(self) -> dict:
        return deepcopy(dict(self))


def _component(part):
    return {
        "designator": part.reference,
        "component_id": part.instance_uuid,
        "value": part.value,
        "footprint": part.footprint,
        "library_ref": ":".join(
            filter(None, (part.libsource_lib, part.libsource_part))
        ),
        "description": part.libsource_description or part.description,
        "parameters": dict(sorted(part.fields.items())),
        "in_bom": part.in_bom,
        "on_board": part.on_board,
        "dnp": part.dnp,
        "hierarchy": {
            "sheet_path": part.sheet_path_names,
            "sheet_path_uuids": part.sheet_path_uuids,
            "instance_uuid": part.instance_uuid,
            "sources": [
                {"instance": s.instance_path, "id": s.record_id, "line": s.line}
                for s in part.sources
            ],
        },
    }


def _net(net):
    return {
        "uid": f"{net.code:012x}",
        "name": net.name,
        "auto_named": net.auto_named,
        "source_sheets": sorted({t.sheet_path for t in net.terminals}),
        "aliases": sorted(set(net.aliases)),
        "graphical": deepcopy(net.graphical),
        "net_class": net.net_class,
        "terminals": [
            {
                "designator": t.designator,
                "pin": t.pin,
                "pin_name": t.pin_name,
                "pin_type": t.pin_type,
                "component_id": t.component_id,
                "sheet_path": t.sheet_path,
                "source_pin_id": t.source_pin_id,
                "nc": t.nc,
            }
            for t in net.terminals
        ],
    }


def netlist_json(netlist: EasyEDANetlist) -> dict:
    """Keep repeated designators distinct via their native component IDs."""
    return {
        "schema": "easyeda_monkey.netlist.a0",
        "generator": "easyeda_powertoys",
        "components": [_component(c) for c in netlist.components],
        "nets": [_net(n) for n in netlist.nets],
        "net_classes": [
            {
                **asdict(c),
                "nets": sorted({n.name for n in netlist.nets if n.net_class == c.name}),
            }
            for c in netlist.net_classes
        ],
        "design": asdict(netlist.design_metadata),
    }


def _indexes(netlist):
    refs = defaultdict(set)
    ids = defaultdict(set)
    nets = defaultdict(set)
    for net in netlist.nets:
        for terminal in net.terminals:
            refs[terminal.designator].add(net.name)
            ids[terminal.component_id].add(net.name)
            nets[net.name].add(terminal.designator)
    return {
        name: {key: sorted(values) for key, values in sorted(rows.items())}
        for name, rows in (
            ("component_to_nets", refs),
            ("component_id_to_nets", ids),
            ("net_to_components", nets),
        )
    }


def _placements(pcb):
    rows = []
    for fp in pcb.footprints:
        ref = fp.get_property_value("Reference")
        if ref:
            rows.append(
                {
                    "designator": ref,
                    "component_id": fp.native_instance_id,
                    "easyeda_uuid": fp.uuid,
                    "comment": fp.get_property_value("Value"),
                    "layer": {"F.Cu": "top", "B.Cu": "bottom"}[fp.layer],
                    "footprint": fp.library_link,
                    "center_x": fp.at_x,
                    "center_y": fp.at_y,
                    "rotation": fp.at_angle,
                    "parameters": {p.name: p.value for p in fp.properties},
                }
            )
    return sorted(rows, key=lambda row: row["designator"])


def _hierarchy(instances):
    # Path names repeat on block reuse. Instance paths retain the native identity.
    documents = []
    links = []
    for i in instances:
        documents.append(
            {
                "sheet_index": i.instance_index,
                "filename": i.source_path.name,
                "path": str(i.source_path),
                "is_top_level": i.is_top_level,
                "sheet_path": i.sheet_path,
                "sheet_path_uuids": i.sheet_path_uuids,
                "sheet_instance_path": i.sheet_instance_path,
                "metadata": {"uuid": i.schematic.uuid},
            }
        )
        if i.parent_sheet_instance_path is not None:
            links.append(
                {
                    "parent_sheet_path": i.parent_sheet_path,
                    "parent_instance_path": i.parent_sheet_instance_path,
                    "sheet_symbol_uid": i.sheet_symbol_uid,
                    "child_sheet_path": i.sheet_path,
                    "child_instance_path": i.sheet_instance_path,
                    "child_filename": i.sheet_file,
                }
            )
    return {
        "schema": "easyeda_monkey.schematic_hierarchy.a0",
        "documents": documents,
        "links": links,
    }


def design_json(design, *, include_indexes: bool, include_pcb: bool) -> dict:
    netlist, graph = design.to_netlist_and_graph()
    result = netlist_json(netlist)
    metadata = result.pop("design")
    result["schema"] = "easyeda_monkey.design.a0"
    result["project"] = {
        "name": design.project.name,
        "filename": design.project_path.name,
        "path": str(design.project_path),
        "text_variables": design.text_variables,
        "board_uuid": design.board_uuid,
        "source_sha256": design.version,
    }
    result["variants"] = [
        {"name": v.name} if v.description is None else asdict(v)
        for v in design.project.variants
    ]
    result["options"] = deepcopy(graph["settings"])
    classes = defaultdict(set)
    for net in netlist.nets:
        if net.net_class:
            classes[net.name].add(net.net_class)
    result["net_name_to_classes"] = {
        name: sorted(names) for name, names in sorted(classes.items())
    }
    result["sheets"] = [
        {
            "filename": i.source_path.name,
            "path": str(i.source_path),
            "sheet_number": i.sheet_number,
            "sheet_path": i.sheet_path,
            "sheet_path_uuids": i.sheet_path_uuids,
            "sheet_instance_path": i.sheet_instance_path,
            "parent_sheet_instance_path": i.parent_sheet_instance_path,
            "title": sheet["title"],
            "company": sheet["company"],
            "revision": sheet["revision"],
            "date": sheet["date"],
        }
        for i, sheet in zip(
            netlist._instances.values(), metadata["sheets"], strict=True
        )
    ]
    result["schematic_hierarchy"] = _hierarchy(netlist._instances.values())
    result["compiled_schematic_graph"] = graph.to_json()
    if include_pcb and design.pcb is not None and (rows := _placements(design.pcb)):
        result["pnp"] = {
            "units": "mm",
            "source_pcb": design.pcb_path.name,
            "coordinates": "document, Y down",
            "placements": rows,
        }
    if include_indexes:
        result["indexes"] = _indexes(netlist)
    return result
