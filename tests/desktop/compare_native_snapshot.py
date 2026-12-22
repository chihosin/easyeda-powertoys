"""Compare an installed-package snapshot with an existing desktop session."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path


def compare_inventories(label, actual, expected):
    actual, expected = Counter(actual), Counter(expected)
    if actual != expected:
        missing = (expected - actual).most_common(3)
        extra = (actual - expected).most_common(3)
        raise ValueError(
            f"{label} differs from native reads. Missing {missing!r}. Extra {extra!r}."
        )


def document_rows(board, kind, doc, pages):
    yield (board, kind, doc["uuid"], doc["name"])
    if kind == "Schematic":
        for page in pages:
            yield (board, "Schematic Page", page["uuid"], page["name"], doc["uuid"])


def native_tree_rows(tree):
    for node in tree["data"]:
        if node["itemType"] == "Board":
            board = node["name"]
            yield (board, "Board")
            for key, kind in (("schematic", "Schematic"), ("pcb", "PCB")):
                if doc := node.get(key):
                    yield from document_rows(board, kind, doc, doc.get("page", []))
        elif node["itemType"] in {"Schematic", "PCB"}:
            yield from document_rows(None, node["itemType"], node, node.get("page", []))


def inspection_rows(boards, unassigned):
    for board in boards:
        name = board["name"]
        yield (name, "Board")
        for doc in board["schematics"]:
            yield from document_rows(name, "Schematic", doc, doc["pages"])
        for doc in board["pcbs"]:
            yield from document_rows(name, "PCB", doc, [])
    for doc in unassigned.get("schematics", []):
        yield from document_rows(None, "Schematic", doc, doc["pages"])
    for doc in unassigned.get("pcbs", []):
        yield from document_rows(None, "PCB", doc, [])


def compare_target(snapshot, inspection, native, target, session):
    tree = native["tree"]
    if snapshot["target"] != target or snapshot["source"]["session"] != session:
        raise ValueError(
            "Snapshot target or session differs from the requested native target."
        )
    if native["netlist"]["project"] != target["project"]:
        raise ValueError("The native netlist names a different project.")
    for record in [snapshot, inspection] if inspection else [snapshot]:
        if (
            record["project"]["uuid"] != tree["uuid"]
            or record["project"]["name"] != tree["friendlyName"]
        ):
            raise ValueError("Project identity differs from the native document tree.")
    active = native["activeBoard"]
    if snapshot["board"]["uuid"] != active["uuid"]:
        raise ValueError("Selected Board UUID differs from the active native Board.")
    compare_inventories(
        "Selected Board",
        inspection_rows([snapshot["board"]], {}),
        native_tree_rows({"data": [active]}),
    )
    rows = list(native_tree_rows(tree))
    if inspection is not None:
        if inspection["session"] != session:
            raise ValueError(
                "Inspection session differs from the requested native session."
            )
        compare_inventories(
            "Project tree",
            inspection_rows(inspection["boards"], inspection.get("unassigned", {})),
            rows,
        )
    return len(rows)


def compare_components(components, native):
    compare_inventories(
        "Component IDs", (row["id"] for row in components), native["componentIds"]
    )
    compare_inventories(
        "Component designators and footprint IDs",
        ((row["designator"], row["footprint"]["uuid"]) for row in components),
        map(tuple, native["netlist"]["components"]),
    )
    layout = native["layout"]
    compare_inventories(
        "Layout components", (row["designator"] for row in components), layout.keys()
    )
    for component in components:
        designator = component["designator"]
        exported = layout[designator]
        # The layout export uses rounded millimeters and a scale differing by 2 ppm in v4.1.126.
        close_position = all(
            math.isclose(
                component[axis] * 0.0254, position, rel_tol=3e-6, abs_tol=0.00001
            )
            for axis, position in zip(("x", "y"), exported["location"], strict=True)
        )
        side = {1: "top", 2: "bottom"}[exported["layer"]]
        if (
            component["footprint"]["name"] != exported["footprint"]
            or not close_position
            or component["rotation"] % 360 != exported["rotation"] % 360
            or component["side"] != side
            or component["locked"] != exported["lock"]
        ):
            raise ValueError(
                f"Component {designator!r} differs from the native auto-layout export."
            )


def compare_pads(components, pads, native):
    canvas_fields = ("id", "number", "layer", "net", "x", "y", "rotation")
    compare_inventories(
        "Physical pad ID, number, layer, net and pose",
        (tuple(row[key] for key in canvas_fields) for row in pads),
        (tuple(row[key] for key in canvas_fields) for row in native["physicalPads"]),
    )
    designators = {row["id"]: row["designator"] for row in components}
    route = native["route"]
    expected = []
    for designator, component in route["components"].items():
        footprint = component["footprint"]
        owner = (
            None
            if designator == "eFREEPADCOMPONENT" and footprint == "FREEPADFOOTPRINT"
            else designator
        )
        for pad_id, number in route["footprintPads"][footprint].items():
            expected.append((owner, number, component["nets"].get(pad_id) or ""))
    compare_inventories(
        "Physical pad owner, number and net",
        (
            (
                None
                if row["component_id"] is None
                else designators[row["component_id"]],
                row["number"],
                row["net"] or "",
            )
            for row in pads
        ),
        expected,
    )
    counts = Counter((owner, number) for owner, number, _ in expected)
    return sum(count > 1 for count in counts.values())


def compare_rules(rules, native):
    if rules != native["rules"]:
        different = [
            key for key in native["rules"] if rules.get(key) != native["rules"][key]
        ]
        raise ValueError(f"Rule data differs from native DRC reads for {different!r}.")
    netlist = native["netlist"]
    tracks = rules["configuration"]["config"]["Physics"]["Track"]
    for name, exported in netlist["trackWidths"].items():
        track = tracks[name]
        native_widths = {
            layer: {key: rule[f"{key}Value"] for key in ("min", "default", "max")}
            for layer, rule in track["form"]["data"].items()
        }
        if (track["unit"], track["isSetDefault"], native_widths) != (
            exported["unit"],
            exported["isDefault"],
            exported["strokeValue"],
        ):
            raise ValueError(
                f"Track rule {name!r} differs from the exported native netlist."
            )
    net_rules = {row["name"]: row for row in rules["net"] if row["type"] == "net"}
    for name, exported in netlist["netRules"].items():
        if "TrackPhysics" in exported["ruleMap"]:
            track = exported["ruleMap"]["TrackPhysics"] or "default"
            if net_rules[name]["Track"] != track:
                raise ValueError(
                    f"Track assignment for {name!r} differs from the exported native netlist."
                )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--editor",
        required=True,
        type=Path,
        help="Path to the native Pro client executable",
    )
    parser.add_argument(
        "--session",
        required=True,
        help="Existing desktop session ID in a disposable copy",
    )
    parser.add_argument("--project", required=True, help="Project UUID")
    parser.add_argument("--board", required=True, help="Exact Board name")
    parser.add_argument("--pcb", required=True, help="PCB UUID")
    parser.add_argument(
        "--snapshot",
        required=True,
        type=Path,
        help="Installed easyeda-powertoys snapshot JSON",
    )
    parser.add_argument(
        "--inspection", type=Path, help="Installed easyeda-powertoys project inspect JSON"
    )
    parser.add_argument(
        "--native-json", type=Path, help="Write the raw native response to a new file"
    )
    args = parser.parse_args()
    target = {key: getattr(args, key) for key in ("project", "board", "pcb")}
    command = [
        str(args.editor),
        "invoke",
        "--session",
        args.session,
        "--timeout",
        "30000",
        "--code-file",
        str(Path(__file__).resolve().with_name("read_native_snapshot.js")),
        "--args",
        json.dumps(target, ensure_ascii=False),
    ]
    try:
        snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
        if snapshot["status"] != "complete":
            raise ValueError("Snapshot is incomplete.")
        inspection = (
            json.loads(args.inspection.read_text(encoding="utf-8"))
            if args.inspection
            else None
        )
        started = time.perf_counter()
        completed = subprocess.run(
            command, capture_output=True, encoding="utf-8", timeout=35, check=False
        )
        wall_ms = round((time.perf_counter() - started) * 1000, 1)
        if args.native_json:
            with args.native_json.open("x", encoding="utf-8") as artifact:
                artifact.write(completed.stdout)
        response = json.loads(completed.stdout)
        if completed.returncode or response.get("ok") is not True:
            raise ValueError(
                f"Native invocation failed. {response.get('error') or completed.stderr}"
            )
        native = response["value"]
        rows = compare_target(snapshot, inspection, native, target, args.session)
        sections = snapshot["sections"]
        components, pads = (sections[name]["data"] for name in ("components", "pads"))
        compare_components(components, native)
        duplicate_numbers = compare_pads(components, pads, native)
        compare_rules(sections["rules"]["data"], native)
        if sections["origin"]["data"] != {
            axis: native["origin"][f"offset{axis.upper()}"] for axis in ("x", "y")
        }:
            raise ValueError(
                "Snapshot canvas origin differs from the native canvas origin."
            )
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        subprocess.TimeoutExpired,
    ) as error:
        print(f"A1 native comparison failed. {error}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "status": "matched",
                "target": target,
                "session": args.session,
                "client_version": snapshot["source"]["client_version"],
                "project_tree_compared": inspection is not None,
                "native_tree_rows": rows,
                "components": len(components),
                "physical_pads": len(pads),
                "standalone_pads": sum(row["component_id"] is None for row in pads),
                "netless_pads": sum(not row["net"] for row in pads),
                "repeated_pad_number_groups": duplicate_numbers,
                "track_rules_in_netlist": sorted(native["netlist"]["trackWidths"]),
                "native_invocations": 1,
                "native_duration_ms": response["durationMs"],
                "native_wall_ms": wall_ms,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
