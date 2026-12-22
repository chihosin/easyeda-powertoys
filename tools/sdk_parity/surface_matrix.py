"""Join a frozen KiCad snapshot, API scope and five reviewed scripts.

The classes are targets. Test IDs identify structural checks, never execution
of the corresponding business operations. Supply scripts in K0 to K4 order.
"""

import argparse
import ast
import csv
import json
import sys
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

DIGESTS = {
    "K0": "6ab5d80f7541be2ae9536c5e3c2c6da6e5aa5509a8c9b41929bad9084d501380",
    "K1": "fecc3b00d31d118fd2d80611fb8bbb54b4f6885df76c1e3116a7aceb6454b8ae",
    "K2": "8eb6f099f54a7a473432c94da2ec93bf9fe59bb3347382bc800176d437a52bbb",
    "K3": "421485b51c69987246918bc9af8ebfcd7701e4d54415dcf6378e6e150b1389f2",
    "K4": "593116c167f0dfdeb0bf9eb5b0b8ecf3287dab2d565fd0360495cc417bda45df",
}

# Receivers were reviewed on these exact script revisions. Line bounds avoid
# conflating e.g. p.net on several PCB types with p.area on Shapely polygons.
RECEIVERS = {
    "K0": [
        (
            8,
            43,
            {
                "design": "KiCadDesign",
                "ki": "KiCadDesign",
                "pcb": "KiCadPcb",
                "fp": "Footprint",
                "pad": "Pad",
                "t": "KiCadNetlistTerminal",
                "net": "KiCadNet",
                "design.get_component('R10')": "KiCadNetlistComponent",
            },
        ),
    ],
    "K1": [
        (
            6,
            31,
            {"pcb": "KiCadPcb", "s": "Segment", "zone": "Zone", "p": "FilledPolygon"},
        )
    ],
    "K2": [
        (
            4,
            32,
            {
                "b": "KiCadPcb",
                "f": "Footprint",
                "s": "Segment",
                "z": "Zone",
                "v": "Via",
                "poly": "FilledPolygon",
                "p.shape": "PadShape",
            },
        ),
        (5, 5, {"p": "Pad Segment Zone Via"}),
        (6, 16, {"p": "Pad"}),
        (29, 29, {"t": "GrLine"}),
        (30, 32, {"t": "GrArc"}),
    ],
    "K3": [
        (
            66,
            112,
            {
                "main": "KiCadSchematic",
                "child": "KiCadSchematic",
                "node": "SchSheet",
                "pin": "SchSheetPin",
                "w": "SchWire",
                "wire": "SchWire",
                "label": "SchGlobalLabel",
                "g": "SchGlobalLabel",
            },
        ),
        (72, 72, {"x": "SchSheetPin"}),
        (73, 73, {"x": "SchHierarchicalLabel"}),
        (
            150,
            301,
            {
                "board": "KiCadPcb",
                "b": "KiCadPcb",
                "f": "Footprint",
                "p": "Pad",
                "KiCadSchematic.from_file(file)": "KiCadSchematic",
            },
        ),
        (196, 196, {"x": "Pad Segment Via Zone"}),
        (206, 206, {"obj": "Pad Segment Via Zone"}),
        (209, 209, {"obj": "Footprint Segment"}),
        (214, 214, {"x": "Layer"}),
        (224, 234, {"obj": "SchSymbol"}),
        (239, 266, {"obj": "Footprint"}),
        (277, 279, {"x": "GrLine GrArc"}),
        (291, 292, {"x": "Segment"}),
        (294, 294, {"x": "Via"}),
        (295, 301, {"x": "Zone"}),
        (
            355,
            367,
            {"sch": "KiCadSchematic", "node": "SchSheet", "p": "SchSheetProperty"},
        ),
        (431, 431, {"pcb": "KiCadPcb", "x": "Zone"}),
    ],
    "K4": [
        (30, 31, {"fp": "Footprint"}),
        (
            47,
            53,
            {
                "b": "KiCadPcb",
                "board": "KiCadPcb",
                "f": "Footprint",
                "restored": "Footprint",
            },
        ),
    ],
}


def script_uses(script, path):
    data = path.read_bytes()
    if sha256(data).hexdigest() != DIGESTS[script]:
        raise ValueError(
            f"{script} script drift: re-review receiver bindings before use"
        )
    tree = ast.parse(data)
    uses = defaultdict(list)
    imports = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "kicad_monkey":
            for alias in node.names:
                imports[alias.asname or alias.name] = alias.name
                uses[alias.name].append(f"{script}:{node.lineno}")
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        receiver = ast.unparse(node.value)
        owners = imports.get(receiver)
        for start, end, mapping in RECEIVERS[script]:
            if start <= node.lineno <= end and receiver in mapping:
                owners = mapping[receiver]
        if owners:
            for owner in owners.split():
                uses[f"{owner}.{node.attr}"].append(f"{script}:{node.lineno}")
    return uses


ALTERNATIVES = {
    "SDK00": "Keep the KiCad converter. Read saved EPRJ3 files with eprj3.Project.read and Stream.parse.",
    "SDK02": "eprj3.Project.read follows the manifest. Check host settings separately with client.Client.",
    "SDK03": "pcb.PCB and eprj3.Document locate native records by board and primitive ID.",
    "SDK04": "schematic.Schematic and schematic_graph.compile_graph check sheets, instances and connections in this revision.",
    "SDK05": "design.Pad and copper.CopperBoard verify transforms and copper geometry.",
    "SDK07": "assembly.read_assembly and assembly.apply_variant read assembly choices for this revision.",
    "SDK10": "layout.layout_snapshot and design.Design verify side, position and rotation.",
    "SDK11": "board_setup.read_board_setup and copper.CopperBoard check physical layers and rules.",
    "SDK14": "schematic.Schematic reads saved sheets and locates properties by native record.",
    "SDK15": "library.Library reads embedded definitions and checks bindings. Keep the original converter for standalone libraries.",
    "SDK16": "drawing.Drawing renders native drawings. Use the original tools for KiCad recordings and drawing sheets.",
    "SDK17": "importlib.metadata.version('easyeda-powertoys') returns the independent distribution version.",
}

DEEP = {
    "LayerType": ("SDK03", "Enum for the Layer constructor argument layer_type."),
    "PadShape": ("SDK05", "K2 reads Pad.shape.value. Check each enum value."),
    "PadType": ("SDK05", "Enum for the Pad constructor argument pad_type."),
    "FilledPolygon": (
        "SDK03",
        "K1 and K2 iterate Zone.filled_polygons and rely on points order.",
    ),
    "SchSheetPin": ("SDK04", "K3 flatten reads sheet pin names and positions."),
    "SchSheetProperty": ("SDK04", "K3 reads sheet property keys and values."),
    "Property": ("SDK05", "Object returned by Footprint property queries and edits."),
}

# Each selected operation can be requested on the corresponding native
# entity. This does not promote its format-specific constructor or serializer.
PROMOTIONS = [
    (
        "FpLine FpPoly FpCurve FpText FpTextBox GrCircle GrRect GrPoly GrCurve GrText GrTextBox",
        "start_x start_y end_x end_y center_x center_y radius width points layer locked text at_angle at_x at_y get_bounds",
        "Check coordinate, bounds, layer and text reads like GrLine and GrArc separately for board and footprint owners.",
    ),
    (
        "SymRectangle SymCircle SymArc SymPolyline SymBezier SymText SymTextBox SchTextBox",
        "start_x start_y end_x end_y mid_x mid_y center_x center_y radius points text at_x at_y at_angle get_bounds",
        "Verify symbol graphic coordinates and text alongside the symbol definition.",
    ),
    (
        "AssemblyComponent EffectiveFootprintProperties EffectiveSymbolProperties VariantOverride",
        "reference",
        "Read assembly choices by reference. Test variant evaluation separately.",
    ),
    ("FpText GrText Property", "is_mirrored", "Check text mirroring on both sides."),
    (
        "Property SchSheetProperty SchSheetPin",
        "key name value at_x at_y at_angle",
        "Verify property keys and values and sheet pins alongside their owners.",
    ),
    (
        "FilledPolygon",
        "points layer",
        "K1 and K2 rely on filled polygon point order and physical layer distinctions.",
    ),
    (
        "PadShape PadType LayerType PinElectricalType PinGraphicStyle",
        "value name",
        "Pad, Layer and SymPin constructors and readers require stable enum names and values.",
    ),
]


def decide(key, row, initial, owner, reason):
    root, _, member = key.partition(".")
    if not member:
        return initial, owner, reason
    if "sexp" in member or member in {
        "from_raw_token",
        "from_library_string",
        "to_kicad_netlist_json",
    }:
        return (
            "D",
            "SDK00",
            "KiCad-specific serialization, parsing or format identifier.",
        )
    if initial in ("A", "B"):
        if member in {
            "to_string",
            "from_string",
            "from_text",
            "to_text",
            "from_json_dict",
            "generator",
            "generator_version",
            "version",
            "unknown_elements",
            "raw",
        }:
            return (
                "C",
                "SDK02",
                "The project document owns the source format and version. Direct KiCad text access is unavailable.",
            )
        if member in {"to_file", "save", "write_project"}:
            return (
                "C",
                "SDK02",
                "Saving requires a full folder copy and reopen verification. Never overwrite an existing project.",
            )
        if member.endswith("_ir") or member in {
            "ir_kwargs",
            "to_svg_group",
            "render_cache",
        }:
            return (
                "D",
                "SDK16",
                "Depends on the KiCad rendering protocol and drawing state.",
            )
        if member in {
            "worksheet_path",
            "set_worksheet",
            "embed_worksheet",
            "symbol_library_table",
            "footprint_library_table",
            "ensure_library_tables",
            "add_footprint_library",
            "add_symbol_library",
        }:
            return (
                "D",
                "SDK15",
                "KiCad drawing sheet or library table binding requires a separate consumer and the matching native format.",
            )
        if key == "Footprint.path":
            return (
                "C",
                "SDK03",
                "K3:249 compares KiCad UUID paths directly. Pro links instances to definitions. Preserve this migration difference.",
            )
        return "A", owner, "Preserve the call and return contract. " + reason
    if (
        root
        in ("PadShape", "PadType", "LayerType", "PinElectricalType", "PinGraphicStyle")
        and row["kind"] == "enum_member"
    ):
        return (
            "A",
            owner,
            "Preserve enum values for Pad, Layer and SymPin constructor arguments. Report missing native representations explicitly.",
        )
    for roots, members, why in PROMOTIONS:
        if root in roots.split() and member in members.split():
            return "A", owner, why
    if key in {
        "ComponentClassRef.name",
        "PadNameGroup.pad_names",
        "GeneratedObject.layer",
        "GeneratedObject.locked",
        "Barcode.layer",
        "Barcode.locked",
    }:
        return (
            "C",
            owner,
            "The owner is reachable through a board or footprint collection. Verify native group, layer and lock semantics first.",
        )
    if not row["module"].startswith("kicad_monkey"):
        return (
            "D",
            owner,
            "Check Python base class behavior with the owning value type.",
        )
    return initial, owner, reason


def unit(key):
    root, _, member = key.partition(".")
    if member in {"at_angle", "rotation_deg", "hatch_orientation"}:
        return "deg"
    if member.endswith("_nm"):
        return "nm"
    if key == "SCH_IU_PER_MM":
        return "IU/mm"
    if member.endswith("_mm") or key.endswith("_MM"):
        return "mm"
    if root in [
        "Pad",
        "Footprint",
        "Segment",
        "Arc",
        "Via",
        "Zone",
        "FilledPolygon",
        "GrLine",
        "GrArc",
        "GrRect",
        "GrCircle",
        "GrPoly",
        "GrCurve",
        "FpLine",
        "FpPoly",
        "FpText",
        "GrText",
        "KiCadPcb",
        "BoundingBox",
        "SchSymbol",
        "SchSheetPin",
        "SchWire",
        "SchGlobalLabel",
        "SchSheet",
        "SchHierarchicalLabel",
    ] and member in [
        "at_x",
        "at_y",
        "size_x",
        "size_y",
        "start_x",
        "start_y",
        "mid_x",
        "mid_y",
        "end_x",
        "end_y",
        "min_x",
        "min_y",
        "max_x",
        "max_y",
        "center_x",
        "center_y",
        "width",
        "height",
        "radius",
        "points",
        "drill",
        "drill_width",
        "drill_height",
        "size",
        "thickness",
        "clearance",
        "connect_pads_clearance",
    ]:
        return "mm"
    return None


def build(snapshot, scope, paths):
    if snapshot["blocked"]:
        raise ValueError(f"blocked snapshot: {snapshot['blocked']}")
    with scope.open(encoding="utf-8-sig") as stream:
        reader = csv.reader(stream)
        next(reader)
        entries = list(reader)
    if Counter(row[0] for row in entries) != Counter(snapshot["exports"]):
        raise ValueError("scope differs from exports")
    if {row[0]: row[1] for row in entries if row[1]} != snapshot["curated"]:
        raise ValueError("curated API differs from scope")
    plans = {k: (c, o, t, b, loc) for k, _, _, loc, c, o, t, b in entries}
    for root, (owner, why) in DEEP.items():
        plans[root] = ("C", owner, root, why, None)
    uses = defaultdict(list)
    syntax = {}
    for script, path in zip(DIGESTS, paths, strict=True):
        for key, refs in script_uses(script, path).items():
            uses[key].extend(refs)
        syntax[script] = [
            {"line": n.lineno, "kind": type(n).__name__, "expression": ast.unparse(n)}
            for n in ast.walk(ast.parse(path.read_bytes()))
            if isinstance(n, (ast.ImportFrom, ast.Import, ast.Subscript))
            or (
                isinstance(n, ast.Call)
                and ast.unparse(n.func)
                in {
                    "str",
                    "bool",
                    "list",
                    "int",
                    "float",
                    "tuple",
                    "json.dump",
                    "json.dumps",
                    "KiCadPcb",
                    "KiCadSchematic",
                    "KiCadDesign",
                    "FootprintPreview",
                }
            )
        ]
    if unknown := (uses.keys() | plans.keys()) - snapshot["rows"].keys():
        raise ValueError(f"unmatched names: {sorted(unknown)}")
    calls = Path(__file__).with_name("calls.py")
    call_lines = defaultdict(set)
    for node in ast.walk(ast.parse(calls.read_bytes())):
        if isinstance(node, ast.Attribute) and ast.unparse(node.value) in {
            "api",
            "enums",
            "package",
        }:
            call_lines[node.attr].add(node.lineno)
    if (
        missing := {k for k, (c, *_) in plans.items() if c in ("A", "B")}
        - call_lines.keys()
    ):
        raise ValueError(f"missing calls.py probes: {sorted(missing)}")
    rows = {}
    for key, row in snapshot["rows"].items():
        root, _, member = key.partition(".")
        initial, owner, target, reason, location = plans[root]
        classification, decision_owner, why = decide(key, row, initial, owner, reason)
        direct = classification in ("A", "B")
        if initial not in ("A", "B"):
            target = root
        rows[key] = {
            **row,
            "unit": unit(key),
            "class": classification,
            "owner": decision_owner,
            "scope": initial if root not in DEEP else "deep",
            "scope_source": location,
            "reason": why,
            "script": sorted(set(uses[key])),
            "probe": [f"calls.py:{n}" for n in sorted(call_lines[key])],
            "target": target + ("." + member if member else "") if direct else None,
            "alternative": None if direct else ALTERNATIVES[decision_owner],
            "reopen": "Recheck when the actual script and an independently verifiable native equivalent are available."
            if classification == "D"
            else None,
            "test_id": f"SDK00.surface.{key}" if direct else None,
            "evidence": "surface.py diff --matrix" if direct else "source review",
            "behavior_verified": False,
        }
    return {
        "rows": rows,
        "exports": len(entries),
        "curated": len(snapshot["curated"]),
        "counts": Counter(row["class"] for row in rows.values()),
        "scripts": DIGESTS,
        "script_syntax": syntax,
        "probe_sha256": sha256(calls.read_bytes()).hexdigest(),
        "limits": [
            "Structural targets only. No business compatibility or script execution inferred.",
            "Empty script list means no direct K0-K4 usage. K0 and K4 are experiments.",
            "Units are contract targets. Null means unspecified or inapplicable.",
            "Errors are explicit raise sites only. Write describes assignment, not nested mutation.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("scope", type=Path)
    parser.add_argument("scripts", type=Path, nargs=5)
    args = parser.parse_args()
    try:
        matrix = build(json.loads(args.snapshot.read_text()), args.scope, args.scripts)
    except (ValueError, OSError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(matrix, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    sys.exit(main())
