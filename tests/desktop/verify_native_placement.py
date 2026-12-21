"""Capture and compare A2 geometry with the native client and its Excellon outputs."""

from __future__ import annotations

import argparse
import base64
import json
import math
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

_SCRIPT = Path(__file__).with_name("read_native_placement.js")
_MIL = 0.0254
_DRILL_TOLERANCE_MM = 0.00005
_DRILL_TOOL = re.compile(r"T(\d+)C(\d+(?:\.\d+)?)$")
_DRILL_HIT = re.compile(r"X(-?\d+(?:\.\d+)?)Y(-?\d+(?:\.\d+)?)$")
_PROFILE = re.compile(r"G(01|02|03)X(-?\d+)Y(-?\d+)(?:I(-?\d+)J(-?\d+))?D(01|02)\*")


def _read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def _dump(path: Path, record: dict) -> None:
    with path.open("x", encoding="utf-8") as file:
        json.dump(record, file, ensure_ascii=False, allow_nan=False, indent=2)
        file.write("\n")


def _invoke(args: argparse.Namespace, operation: str) -> dict:
    target = {key: getattr(args, key) for key in ("project", "board", "pcb")}
    result = subprocess.run(
        [
            str(args.client),
            "invoke",
            "--session",
            args.session,
            "--args",
            json.dumps({**target, "operation": operation}),
            "--code-file",
            str(_SCRIPT),
        ],
        capture_output=True,
        timeout=75,
        check=False,
    )
    envelope = json.loads(result.stdout)
    if result.returncode or envelope.get("ok") is not True:
        raise ValueError(f"Native {operation} failed. {envelope.get('error')}")
    return envelope["value"]


def _capture(args: argparse.Namespace) -> int:
    capture = json.loads(_invoke(args, "capture")["payload"])
    _dump(args.out, capture)
    if args.gerber_out:
        zip_bytes = base64.b64decode(_invoke(args, "gerber")["base64"], validate=True)
        with args.gerber_out.open("xb") as file:
            file.write(zip_bytes)
    return 0


def _outline_segments(outline: list) -> list:
    edges = []
    for row in outline:
        if row["kind"] in ("line", "arc"):
            edges.append(
                (
                    (row["StartX"], row["StartY"]),
                    (row["EndX"], row["EndY"]),
                    row.get("ArcAngle", 0),
                )
            )
            continue
        x, y, *commands = row["Path"]
        start = x, y
        angle = 0
        steps = iter(commands)
        for entry in steps:
            if entry == "L":
                angle = 0
                continue
            if entry == "ARC":
                angle, entry = next(steps), next(steps)
            if isinstance(entry, str):
                raise TypeError(f"Unsupported outline path opcode {entry!r}.")
            end = entry, next(steps)
            edges.append((start, end, angle))
            start = end
    return edges


def _drills(archive: ZipFile, name: str) -> list[tuple[float, float, float]]:
    lines = archive.read(name).decode("ascii").splitlines()
    if (
        not any(line.startswith("METRIC,") for line in lines)
        or "G90" not in lines
        or not lines
        or lines[-1] != "M30"
    ):
        raise ValueError(f"Expected metric absolute coordinates in {name}.")
    tools = {}
    active = None
    hits = []
    for line in lines:
        if match := _DRILL_TOOL.fullmatch(line):
            tools[match[1]] = float(match[2])
        elif line.startswith("T") and line[1:] in tools:
            active = tools[line[1:]]
        elif match := _DRILL_HIT.fullmatch(line):
            if active is None:
                raise ValueError(f"No tool selected at {line!r} in {name}.")
            hits.append((float(match[1]), float(match[2]), active))
        elif (
            line
            and not line.startswith(";")
            and (
                line not in {"M48", "%", "G05", "G90", "M30"}
                and not line.startswith("METRIC,")
            )
        ):
            raise ValueError(f"Unexpected Excellon command {line!r} in {name}.")
    return hits


def _gerber_outline(archive: ZipFile) -> list:
    gerber = archive.read("Gerber_BoardOutlineLayer.GKO").decode("ascii")
    if "%FSLAX45Y45*%" not in gerber or "%MOMM*%" not in gerber:
        raise ValueError("Expected absolute 4:5 metric Gerber board outline.")
    edges = []
    start = None
    for line in gerber.splitlines():
        if not line.startswith(("G01X", "G02X", "G03X")):
            continue
        match = _PROFILE.fullmatch(line)
        if match is None:
            raise ValueError(f"Unsupported Gerber outline command {line!r}.")
        kind, x, y, i, j, draw = match.groups()
        end = int(x) / 1e5, int(y) / 1e5
        if draw == "01":
            if start is None:
                raise ValueError("Gerber draw started without a position.")
            turn = 0
            if kind != "01":
                dx, dy = int(i) / 1e5, int(j) / 1e5
                initial = math.atan2(-dy, -dx)
                final = math.atan2(end[1] - start[1] - dy, end[0] - start[0] - dx)
                turn = math.degrees((final - initial) % math.tau)
                if kind == "02":
                    turn -= 360
            edges.append((start, end, turn))
        start = end
    return edges


def _hole_at(hit: tuple, x: float, y: float, diameter: float | None = None) -> bool:
    return math.dist(
        (hit[0], hit[1]), (x * _MIL, y * _MIL)
    ) <= _DRILL_TOLERANCE_MM and (
        diameter is None or abs(hit[2] - diameter * _MIL) <= _DRILL_TOLERANCE_MM
    )


def _fabrication(capture: dict, path: Path) -> dict:
    if capture["origin"] != {"offsetX": 0, "offsetY": 0}:
        raise ValueError(
            "This 1101 oracle expects the measured zero fabrication origin."
        )
    with ZipFile(path) as archive:
        pth = _drills(archive, "Drill_PTH_Through.DRL")
        npth = _drills(archive, "Drill_NPTH_Through.DRL")
        via = _drills(archive, "Drill_PTH_Through_Via.DRL")
        drawn = _gerber_outline(archive)
    if Counter(via) - Counter(pth):
        raise ValueError(
            "Via-only drill records differ from the matching general PTH records."
        )
    pad_hits = list((Counter(pth) - Counter(via)).elements())
    geometry_pads = [row for row in capture["pads"] if row["Hole"] is not None]
    rejected = []
    matched = []
    for pad in geometry_pads:
        if pad["Hole"][0] == "ROUND" and pad["HoleOffsetX"] == pad["HoleOffsetY"] == 0:
            possible = pad_hits if pad["Metallization"] else npth
            if any(
                _hole_at(hole, pad["X"], pad["Y"], pad["Hole"][1]) for hole in possible
            ):
                matched.append(pad["PrimitiveId"])
                continue
        rejected.append(pad)
    fills = [
        row["Path"][1:]
        for row in capture["multilayer_fills"]
        if row["Path"][0] == "CIRCLE"
    ]
    unmatched = [
        hole
        for hole in npth
        if not any(_hole_at(hole, x, y, 2 * radius) for x, y, radius in fills)
    ]
    via_matched = [
        row["PrimitiveId"]
        for row in capture["vias"]
        if any(_hole_at(hole, row["X"], row["Y"], row["HoleDiameter"]) for hole in via)
    ]
    no_hole = _pad(capture, {"designator": "J1", "pad": "C1"})
    any_hit = any(_hole_at(hit, no_hole["X"], no_hole["Y"]) for hit in pth + npth)

    native = _outline_segments(capture["outline"])
    unconfirmed_edges = list(drawn)
    for a, b, angle in native:
        for index, (c, d, turn) in enumerate(unconfirmed_edges):
            if (
                math.dist(tuple(x * _MIL for x in a), c) <= _DRILL_TOLERANCE_MM
                and math.dist(tuple(x * _MIL for x in b), d) <= _DRILL_TOLERANCE_MM
                and abs(angle - turn) <= 0.001
            ):
                unconfirmed_edges.pop(index)
                break
    return {
        "drills_mm": {"plated_pads": pad_hits, "plated_vias": via, "non_plated": npth},
        "board_fill_holes": len(npth) - len(unmatched),
        "npth_without_board_fill_mm": unmatched,
        "via_matches": via_matched,
        "pad_matches": matched,
        "pad_hole_api_unconfirmed": rejected,
        "no_hole_example": {
            "designator": no_hole["owner"],
            "pad": no_hole["PadNumber"],
            "id": no_hole["PrimitiveId"],
            "xy_mil": [no_hole["X"], no_hole["Y"]],
            "api_hole": no_hole["Hole"],
            "drill_at_center": any_hit,
        },
        "outline": {
            "native_segments": len(native),
            "gerber_segments": len(drawn),
            "native_arcs": sum(angle != 0 for _, _, angle in native),
            "unconfirmed_gerber_segments": unconfirmed_edges,
            "consistent": len(native) == len(drawn) and not unconfirmed_edges,
        },
    }


def _pad(capture: dict, endpoint: dict) -> dict:
    matches = [
        row
        for row in capture["pads"]
        if (row["owner"], row["PadNumber"]) == (endpoint["designator"], endpoint["pad"])
    ]
    if len(matches) != 1:
        raise ValueError(
            f"Expected one native pad for {endpoint!r}. Found {len(matches)}."
        )
    return matches[0]


def _summary(capture: dict) -> dict:
    profile = _outline_segments(capture["outline"])
    return {
        "target": capture["target"],
        "counts": {
            "components": len(capture["components"]),
            "pads": len(capture["pads"]),
            "top_only_pads": sum(row["Layer"] == 1 for row in capture["pads"]),
            "top_copper_pads": sum(row["Layer"] in (1, 12) for row in capture["pads"]),
            "pad_api_no_hole": sum(row["Hole"] is None for row in capture["pads"]),
            "outline_segments": len(profile),
            "arcs": sum(angle != 0 for _, _, angle in profile),
            "editable_copper": len(capture["copper"]),
            "vias": len(capture["vias"]),
            "native_drc": capture["drc"]["totalCount"],
        },
        "drc_groups": capture["drc"]["groups"],
    }


def _indexed(rows: list, key: str = "PrimitiveId") -> dict:
    indexed = {row[key]: row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError(f"Native observation contained duplicate {key} values.")
    return indexed


def _changed(before: dict, after: dict) -> list:
    return [
        key
        for key in sorted(before.keys() | after.keys())
        if before.get(key) != after.get(key)
    ]


def _components(capture: dict) -> dict:
    rows = {}
    for name, component in _indexed(capture["components"], "Designator").items():
        footprint = component["Footprint"]
        if footprint and footprint.get("libraryUuid") == capture["target"]["project"]:
            footprint = {**footprint, "libraryUuid": "project-local"}
        rows[name] = {**component, "Footprint": footprint}
    return rows


def _differences(before: dict, after: dict, task: dict) -> dict:
    endpoints = []
    for pair in task["pad_pairs"]:
        rows = []
        for capture in (before, after):
            a, b = (_pad(capture, pair[endpoint]) for endpoint in ("from", "to"))
            points = [(a["X"], a["Y"]), (b["X"], b["Y"])]
            rows.append(
                {
                    "pad_ids": [a["PrimitiveId"], b["PrimitiveId"]],
                    "nets": [a["Net"], b["Net"]],
                    "xy_mil": points,
                    "mm": math.dist(*points) * _MIL,
                }
            )
        allowed = (
            rows[1]["mm"] <= pair["max_mm"]
            if "max_mm" in pair
            else rows[1]["mm"] < rows[0]["mm"]
        )
        endpoints.append(
            {**pair, "before": rows[0], "after": rows[1], "satisfied": allowed}
        )
    components = [_components(capture) for capture in (before, after)]
    moved = _changed(*components)
    fixed = {
        name: {
            "before": components[0][name],
            "after": components[1][name],
            "unchanged": name not in moved,
        }
        for name in task["fixed"]
    }
    allowed_placement_fields = {"X", "Y", "Rotation"}
    moved_pads = set(task["movable"])
    pad_rows = []
    for capture in before, after:
        pad_rows.append(
            _indexed(
                [
                    {
                        key: value
                        for key, value in pad.items()
                        if pad["owner"] not in moved_pads
                        or key not in allowed_placement_fields
                    }
                    for pad in capture["pads"]
                ]
            )
        )
    moved_instances = {
        name: {"before": components[0][name], "after": components[1][name]}
        for name in moved
        if name in moved_pads and all(name in rows for rows in components)
    }
    arbitrary_metadata_changes = [
        name
        for name, rows in moved_instances.items()
        if any(
            rows["before"][key] != rows["after"].get(key)
            for key in rows["before"].keys() - allowed_placement_fields
        )
    ]
    drc_positions = []
    for capture in before, after:
        by_violation = defaultdict(list)
        for row in capture["drc"]["violations"]:
            identity = json.dumps(
                {
                    key: value
                    for key, value in row.items()
                    if key not in {"globalIndex", "position"}
                },
                sort_keys=True,
            )
            by_violation[identity].append(row.get("position"))
        drc_positions.append(
            {
                key: sorted(values, key=json.dumps)
                for key, values in by_violation.items()
            }
        )
    drc = [
        Counter({key: len(positions) for key, positions in entries.items()})
        for entries in drc_positions
    ]
    moved_violations = [
        {
            "identity": json.loads(key),
            "before": drc_positions[0][key],
            "after": drc_positions[1][key],
        }
        for key in sorted(drc_positions[0].keys() & drc_positions[1].keys())
        if drc[0][key] == drc[1][key] and drc_positions[0][key] != drc_positions[1][key]
    ]
    full = [
        {name: capture["drc"][name] for name in ("totalCount", "groups", "violations")}
        for capture in (before, after)
    ]
    return {
        "metadata_changes_on_moved_components": arbitrary_metadata_changes,
        "added_or_removed_components": sorted(
            components[0].keys() ^ components[1].keys()
        ),
        "required_same_board_pcb": all(
            before["target"][key] == after["target"][key] for key in ("board", "pcb")
        ),
        "moved": moved_instances,
        "other_component_changes": sorted(set(moved) - moved_pads),
        "fixed": fixed,
        "measurements": endpoints,
        "pad_changes_outside_movable_pose": _changed(*pad_rows),
        "outline_changes": _changed(
            *[_indexed(capture["outline"]) for capture in (before, after)]
        ),
        "protected_copper_changes": _changed(
            *[
                _indexed(capture["copper"] + capture["vias"])
                for capture in (before, after)
            ]
        ),
        "mounting_geometry_changes": _changed(
            *[_indexed(capture["multilayer_fills"]) for capture in (before, after)]
        ),
        "drc": {
            "before": full[0],
            "after": full[1],
            "new": [json.loads(row) for row in (drc[1] - drc[0]).elements()],
            "cleared": [json.loads(row) for row in (drc[0] - drc[1]).elements()],
            "position_changes": moved_violations,
        },
    }


def _compare_drill_shapes(expected: list, actual: list, tolerance: float) -> dict:
    unmatched = list(actual)
    missing = []
    for hit in expected:
        for index, found in enumerate(unmatched):
            if (
                math.dist(hit[:2], found[:2]) <= tolerance
                and abs(hit[2] - found[2]) <= tolerance
            ):
                unmatched.pop(index)
                break
        else:
            missing.append(hit)
    return {"missing_drill_shapes_mm": missing, "extra_drill_shapes_mm": unmatched}


def _native_film_inventory(tree: ElementTree.Element, fabrication: dict) -> dict:
    groups = {row.get("id"): row for row in tree.iter() if row.get("id") is not None}
    plated = (
        fabrication["drills_mm"]["plated_pads"]
        + fabrication["drills_mm"]["plated_vias"]
    )
    expected = [plated, fabrication["drills_mm"]["non_plated"]]
    drill_groups = [groups[id] for id in ("l-drill-0", "l-drill-1")]
    actual = [
        [
            (
                float(shape.attrib["cx"]),
                float(shape.attrib["cy"]),
                2 * float(shape.attrib["r"]),
            )
            for shape in group
            if shape.tag.endswith("}circle")
        ]
        for group in drill_groups
    ]
    matches = [
        _compare_drill_shapes(a, b, 0.0001)
        for a, b in zip(expected, actual, strict=True)
    ]
    outline = groups["l-mechanical-outline"]
    return {
        "source": "native_films",
        "top_paste_shapes": len(groups["l-top-paste"]),
        "outline_segments": sum(
            len(re.findall(r"\b[LA]\b", shape.attrib.get("d", ""))) for shape in outline
        ),
        "outlined_arcs": sum(
            len(re.findall(r"\bA\b", shape.attrib.get("d", ""))) for shape in outline
        ),
        "plated_shapes": len(actual[0]),
        "non_plated_shapes": len(actual[1]),
        "other_hole_shapes": sum(len(group) for group in drill_groups)
        - sum(map(len, actual)),
        "plated_mm": matches[0],
        "non_plated_mm": matches[1],
    }


def _svg_inventory(capture: dict, path: Path, fabrication: dict | None) -> dict:
    top = {row["PrimitiveId"] for row in capture["pads"] if row["Layer"] in (1, 12)}
    tree = ElementTree.parse(path).getroot()
    if fabrication is not None and any(
        row.get("id") == "easyeda-native-films" for row in tree
    ):
        return _native_film_inventory(tree, fabrication)
    lands = Counter(
        row.attrib["data-id"]
        for row in tree.iter()
        if row.get("data-kind") == "pad_land" and "data-id" in row.attrib
    )
    hole_group = next(
        (
            row
            for row in tree.iter()
            if row.get("data-role") == "holes" and row.tag.endswith("}g")
        ),
        None,
    )
    circles = (
        []
        if hole_group is None
        else [
            tuple(float(row.attrib[key]) for key in ("cx", "cy", "r"))
            for row in hole_group
            if row.tag.endswith("}circle")
        ]
    )
    missing_lands = sorted(top - lands.keys())
    extra_lands = sorted(lands.keys() - top)
    duplicate_lands = sorted(id for id, count in lands.items() if count != 1)
    result = {
        "expected_pad_lands": len(top),
        "rendered_pad_lands": len(lands),
        "missing_pad_ids": missing_lands,
        "extra_pad_ids": extra_lands,
        "duplicate_pad_ids": duplicate_lands,
        "round_hole_shapes": len(circles),
    }
    if fabrication is not None:
        x0, y0 = (float(value) / 1e6 for value in tree.attrib["data-origin-nm"].split())
        unit_mm = float(tree.attrib["data-unit-nm"]) / 1e6
        actual = [
            (x * unit_mm + x0, y0 - y * unit_mm, radius * unit_mm * 2)
            for x, y, radius in circles
        ]
        result.update(
            _compare_drill_shapes(
                [hit for hits in fabrication["drills_mm"].values() for hit in hits],
                actual,
                _DRILL_TOLERANCE_MM,
            ),
            other_hole_shapes=0
            if hole_group is None
            else len(hole_group) - len(circles),
        )
    return result


def _analyze(args: argparse.Namespace) -> int:
    before = _read(args.before)
    report = {"before": _summary(before)}
    if args.before_gerber:
        report["before"]["fabrication"] = _fabrication(before, args.before_gerber)
    if args.before_svg:
        report["before"]["svg"] = _svg_inventory(
            before, args.before_svg, report["before"].get("fabrication")
        )
    result = 0
    if args.after is not None:
        after = _read(args.after)
        report["after"] = _summary(after)
        if args.after_gerber:
            report["after"]["fabrication"] = _fabrication(after, args.after_gerber)
        if args.after_svg:
            report["after"]["svg"] = _svg_inventory(
                after, args.after_svg, report["after"].get("fabrication")
            )
        comparison = _differences(before, after, _read(args.task))
        report["comparison"] = comparison
        fabrication = [report[key].get("fabrication") for key in ("before", "after")]
        if all(fabrication):
            old, new = fabrication
            same_drills = all(
                Counter(hits) == Counter(new["drills_mm"][kind])
                for kind, hits in old["drills_mm"].items()
            )
            comparison["fabrication"] = {
                "same_drills": same_drills,
                "native_outline_matches_gerber": all(
                    row["outline"]["consistent"] for row in fabrication
                ),
                "no_drill_at_J1_C1": all(
                    row["no_hole_example"]["api_hole"] is None
                    and not row["no_hole_example"]["drill_at_center"]
                    for row in fabrication
                ),
            }
        images = {}
        for phase in ("before", "after"):
            stage = report[phase]
            if "svg" not in stage:
                continue
            svg = stage["svg"]
            counts = stage["counts"]
            if svg.get("source") == "native_films":
                images[phase] = (
                    svg["outline_segments"] == counts["outline_segments"]
                    and svg["outlined_arcs"] == counts["arcs"]
                    and svg["top_paste_shapes"] == counts["top_only_pads"]
                    and not svg["other_hole_shapes"]
                    and not any(svg["plated_mm"].values())
                    and not any(svg["non_plated_mm"].values())
                )
            else:
                images[phase] = not any(
                    svg.get(key)
                    for key in (
                        "missing_pad_ids",
                        "extra_pad_ids",
                        "duplicate_pad_ids",
                        "missing_drill_shapes_mm",
                        "extra_drill_shapes_mm",
                        "other_hole_shapes",
                    )
                )
        if images:
            comparison["svg_matches"] = images
        stable_keys = (
            "metadata_changes_on_moved_components",
            "added_or_removed_components",
            "other_component_changes",
            "pad_changes_outside_movable_pose",
            "outline_changes",
            "protected_copper_changes",
            "mounting_geometry_changes",
        )
        invariant = comparison["required_same_board_pcb"] and all(
            not comparison[key] for key in stable_keys
        )
        verified = (
            invariant
            and all(comparison.get("fabrication", {}).values())
            and all(images.values())
            and bool(comparison["moved"])
            and not comparison["drc"]["new"]
            and all(row["satisfied"] for row in comparison["measurements"])
        )
        report["status"] = "verified" if verified else "different"
        result = 0 if verified else 1
    _dump(args.out, report)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    capture = modes.add_parser(
        "capture", help="Read an existing session with its target PCB already focused."
    )
    for name in ("session", "project", "board", "pcb"):
        capture.add_argument(f"--{name}", required=True)
    capture.add_argument("--client", type=Path, required=True)
    capture.add_argument("--out", type=Path, required=True)
    capture.add_argument("--gerber-out", type=Path)
    analyze = modes.add_parser(
        "analyze", help="Inventory a capture and optionally compare a reopened edit."
    )
    for name in (
        "before",
        "after",
        "task",
        "before-gerber",
        "after-gerber",
        "before-svg",
        "after-svg",
        "out",
    ):
        analyze.add_argument(f"--{name}", type=Path, required=name in {"before", "out"})
    args = parser.parse_args()
    if args.mode == "capture":
        return _capture(args)
    if bool(args.after) != bool(args.task):
        parser.error("Pass --after and --task together.")
    return _analyze(args)


if __name__ == "__main__":
    raise SystemExit(main())
