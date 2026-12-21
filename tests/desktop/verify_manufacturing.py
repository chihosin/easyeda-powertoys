"""Verify native films and assembly tables against the delivered LED project."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from gerbonara import GerberFile
from gerbonara.graphic_objects import Line
from gerbonara.utils import MM

_LED_DISABLED = {
    "J1": {"lcsc": "C49257", "fit": "manual"},
    "R1": {"lcsc": "C21190", "fit": "dnp"},
    "D1": {"lcsc": "C2286", "fit": "smt"},
}
_VARIANTS = {
    "led-disabled": _LED_DISABLED,
    "led-enabled": {**_LED_DISABLED, "R1": {"lcsc": "C21190", "fit": "smt"}},
}
_FILMS = {
    "top": {
        "copper": ("Gerber_TopLayer.GTL", "TopLayer"),
        "mask": ("Gerber_TopSolderMaskLayer.GTS", "TopSolderMaskLayer"),
        "silk": ("Gerber_TopSilkscreenLayer.GTO", "TopSilkscreenLayer"),
        "paste": ("Gerber_TopPasteMaskLayer.GTP", "TopPasteMaskLayer"),
    },
    "bottom": {
        "copper": ("Gerber_BottomLayer.GBL", "BottomLayer"),
        "mask": ("Gerber_BottomSolderMaskLayer.GBS", "BottomSolderMaskLayer"),
        "silk": ("Gerber_BottomSilkscreenLayer.GBO", "BottomSilkscreenLayer"),
        "paste": ("Gerber_BottomPasteMaskLayer.GBP", "BottomPasteMaskLayer"),
    },
}
_OUTLINE = ("Gerber_BoardOutlineLayer.GKO", "BoardOutlineLayer")
_FACTORY_FILES = {
    "manifest.json",
    "gerber.zip",
    "bom.csv",
    "placements.csv",
    "native/bom.tsv",
    "native/placements.tsv",
    "top.svg",
    "bottom.svg",
}
_MIL_MM = Decimal("0.0254")
_XY = re.compile(r"X([+-]?\d+(?:\.\d+)?)Y([+-]?\d+(?:\.\d+)?)")
_TOOL = re.compile(r"T(\d+)C([0-9.]+)")
_TOOL_SELECT = re.compile(r"T(\d+)")


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    return json.dumps(
        data, ensure_ascii=False, sort_keys=True, allow_nan=False
    ).encode()


def project_sha(path: Path):
    files = list(path.parent.rglob("*"))
    require(not any(item.is_symlink() for item in files), "Project contains a symlink")
    if path.suffix == ".eprj3":
        return sha(
            canonical(
                {
                    item.relative_to(path.parent).as_posix(): sha(item.read_bytes())
                    for item in files
                    if item.is_file()
                }
            )
        )
    return sha(path.read_bytes())


def bind(archive, job: Path, project: Path, variant: dict):
    require(
        Counter(archive.namelist()) == Counter(_FACTORY_FILES),
        "Factory ZIP inventory differs",
    )
    manifest = json.loads(archive.read("manifest.json"))
    require(
        set(manifest["files"]) == _FACTORY_FILES - {"manifest.json"},
        "Manifest inventory differs",
    )
    for filename, expected in manifest["files"].items():
        data = archive.read(filename)
        require(
            data and expected == {"bytes": len(data), "sha256": sha(data)},
            f"{filename} size or digest differs",
        )

    status = json.loads((job / "status.json").read_bytes())
    require(status["status"] == "verified", "Routing candidate is unverified")
    sealed_keys = ("binding", "source", "artifacts", "reopened_target", "proof")
    require(
        sha(canonical({key: status[key] for key in sealed_keys}))
        == status["candidate_id"],
        "Routing candidate identity differs from its sealed evidence",
    )
    for name, entry in status["artifacts"].items():
        artifact = job / entry["file"]
        require(
            artifact.resolve().is_relative_to(job.resolve()),
            f"Unsafe candidate artifact {name}",
        )
        digest = (
            project_sha(artifact) if name == "project" else sha(artifact.read_bytes())
        )
        require(digest == entry["sha256"], f"Candidate artifact {name} differs")
    delivered_sha = project_sha(project)
    require(
        delivered_sha == status["artifacts"]["project"]["sha256"],
        "Delivered project differs from verified route",
    )
    target = status["reopened_target"]
    expected_binding = {
        "candidate_id": status["candidate_id"],
        "project_sha256": delivered_sha,
        "board": target["board"],
        "pcb": target["pcb"],
        "variant": variant,
    }
    require(
        manifest["binding"] == expected_binding,
        "Factory ZIP is bound to another design or variant",
    )
    require(
        manifest["target"]
        == {
            "project": sha(project.parent.as_posix().encode()),
            "board": target["board"],
            "pcb": target["pcb"],
        },
        "Native manufacturing export targets a different folder project or PCB",
    )
    require(
        manifest.get("native_export_calls") == {"BOM": 1, "PnP": 1, "Gerber": 1},
        "Expected one native export per deliverable",
    )
    require(
        re.fullmatch(r"sha256:[0-9a-f]{64}", manifest["design_digest"]),
        "Invalid design digest",
    )
    board = json.loads((job / status["artifacts"]["after"]["file"]).read_bytes())
    for proof in (board["drc"], manifest["native_drc"]):
        require(
            proof["state"] == "passed"
            and proof["totalCount"] == proof["failedItems"] == 0
            and not proof["violations"],
            "Verified design must pass complete native PCB DRC",
        )
    require(not board["ratlines"], "Verified design has open nets")
    return manifest, board


def table(data, *, native=False):
    encoding, delimiter = ("utf-16", "\t") if native else ("utf-8-sig", ",")
    reader = csv.DictReader(
        io.StringIO(data.decode(encoding), newline=""), delimiter=delimiter, strict=True
    )
    require(
        reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames),
        "Table header is ambiguous",
    )
    result = list(reader)
    require(
        result and all(None not in row and None not in row.values() for row in result),
        "Missing table rows or values",
    )
    return result


def by_ref(rows, *, grouped=False):
    result = {}
    for row in rows:
        refs = (
            [name.strip() for name in row["Designator"].split(",")]
            if grouped
            else [row["Designator"]]
        )
        if grouped:
            require(
                int(row["Quantity"]) == len(refs),
                f"BOM group quantity differs for {refs}",
            )
        for ref in refs:
            require(
                ref and ref not in result, f"Missing or duplicate component {ref!r}"
            )
            result[ref] = row
    return result


def decimal(value):
    number = Decimal(value)
    require(number.is_finite(), f"Non-finite numeric value {value!r}")
    return number


def mm(value):
    require(value.endswith("mm"), f"Expected millimetres in native value {value!r}")
    return decimal(value[:-2])


def assembly(archive, board, variant):
    parts = _VARIANTS.get(variant["name"])
    require(parts is not None and variant["parts"] == parts, "Assembly variant differs")
    native_bom = by_ref(
        table(archive.read("native/bom.tsv"), native=True), grouped=True
    )
    native_pnp = by_ref(table(archive.read("native/placements.tsv"), native=True))
    require(
        set(native_bom) == set(native_pnp) == set(parts),
        "Native tables do not account for all PCB refs",
    )
    procurement = by_ref(table(archive.read("bom.csv")), grouped=True)
    machine = by_ref(table(archive.read("placements.csv")))
    require(
        set(procurement)
        == {ref for ref, part in parts.items() if part["fit"] != "dnp"},
        "Factory BOM differs from the requested purchasing list",
    )
    require(
        set(machine) == {ref for ref, part in parts.items() if part["fit"] == "smt"},
        "JLC placement list differs from the requested SMT population",
    )
    by_pose = {row["Designator"]: row for row in board["components"]}
    origin = board["origin"]
    for ref, expected in parts.items():
        pose, native, bom = by_pose[ref], native_pnp[ref], native_bom[ref]
        require(bom["Supplier Part"] == expected["lcsc"], f"{ref}: native LCSC differs")
        require(
            native["Footprint"] == bom["Footprint"] == pose["Footprint"]["name"],
            f"{ref}: footprint differs",
        )
        require(
            native["SMD"] == ("No" if ref == "J1" else "Yes"),
            f"{ref}: native SMD flag differs",
        )
        require(
            native["Layer"] == {1: "T", 2: "B"}[pose["Layer"]],
            f"{ref}: native placement side differs",
        )
        angle = decimal(native["Rotation"]) - decimal(str(pose["Rotation"]))
        require(
            abs(math.remainder(float(angle), 360)) <= 0.011,
            f"{ref}: native angle differs from the PCB pose",
        )
        for field, axis in (("Ref X", "X"), ("Ref Y", "Y")):
            expected_mm = (
                decimal(str(pose[axis])) - decimal(str(origin["offset" + axis]))
            ) * _MIL_MM
            require(
                abs(mm(native[field]) - expected_mm) <= Decimal("0.00055"),
                f"{ref}: native {field} differs from the origin-relative PCB pose",
            )
        if ref in procurement:
            for field, value in {
                "LCSC Part #": bom["Supplier Part"],
                "Comment": bom["Comment"],
                "Footprint": bom["Footprint"],
            }.items():
                require(
                    procurement[ref][field] == value,
                    f"{ref}: derived procurement {field} differs",
                )

    for ref, cpl in machine.items():
        native = native_pnp[ref]
        side, cpl_side = {"D1": ("B", "Bottom"), "R1": ("T", "Top")}[ref]
        require(
            native["Layer"] == side and cpl["Layer"] == cpl_side,
            f"{ref}: placement is on the wrong side",
        )
        for axis in ("Mid X", "Mid Y"):
            require(
                abs(decimal(cpl[axis]) - mm(native[axis])) <= Decimal("0.00005"),
                f"{ref}: derived {axis} differs from the native centroid",
            )
        angle = decimal(cpl["Rotation"]) - decimal(native["Rotation"])
        require(
            abs(math.remainder(float(angle), 360)) <= 0.005,
            f"{ref}: derived rotation differs from the native angle",
        )
    return {
        "native_bom": native_bom,
        "native_centroids": native_pnp,
        "factory_bom": procurement,
        "factory_cpl": machine,
    }


def drills(data, plating):
    lines = data.decode("ascii").splitlines()
    require(
        f";TYPE={plating}" in lines
        and any(line.startswith("METRIC,LZ") for line in lines),
        f"Missing native metric {plating} drill header",
    )
    require(lines[-1] == "M30", "Drill file lacks M30 terminator")
    tools, hits = {}, []
    tool = None
    for line in lines:
        if match := _TOOL.fullmatch(line):
            tools[match[1]] = decimal(match[2])
        elif match := _TOOL_SELECT.fullmatch(line):
            tool = match[1]
        elif line.startswith(("X", "Y")):
            match = _XY.fullmatch(line)
            require(match and tool in tools, f"Unsupported drill coordinate {line!r}")
            hits.append((decimal(match[1]), decimal(match[2]), tools[tool]))
    require(hits and len(set(hits)) == len(hits), f"Missing or repeated {plating} hits")
    return hits


def board_drills(board):
    origin = board["origin"]

    def hit(x, y, diameter):
        return tuple(
            decimal(str(value)) * _MIL_MM
            for value in (x - origin["offsetX"], y - origin["offsetY"], diameter)
        )

    plated, non_plated = [], []
    for row in board["pads"]:
        if hole := row["Hole"]:
            require(
                row["Layer"] == 12 and hole[0] == "ROUND" and len(hole) == 2,
                f"Unsupported pad drill {row['PrimitiveId']}",
            )
            (plated if row["Metallization"] else non_plated).append(
                hit(row["X"], row["Y"], hole[1])
            )
    vias = [
        hit(row["X"], row["Y"], row["HoleDiameter"])
        for row in board["vias"]
        if row["ViaType"] == 0
    ]
    for row in board["holes"]:
        (path,) = row["path"]
        kind, x, y, radius = path
        require(
            row["Layer"] == 12 and kind == "CIRCLE",
            "Expected round non-plated hole source",
        )
        non_plated.append(hit(x, y, 2 * radius))
    return plated + vias, non_plated, vias


def match_drills(observed, expected, role):
    remaining = list(observed)
    require(len(remaining) == len(expected), f"{role} count differs")
    maximum = 0.0
    for x, y, diameter in expected:
        matches = [
            (i, math.hypot(float(x - u), float(y - v)))
            for i, (u, v, actual) in enumerate(remaining)
            if abs(diameter - actual) <= Decimal("0.00005")
        ]
        near = [(index, error) for index, error in matches if error <= 0.002]
        require(len(near) == 1, f"{role}: no unique drill at {(x, y, diameter)}")
        index, error = near[0]
        maximum = max(maximum, error)
        remaining.pop(index)
    return {"count": len(expected), "max_center_error_mm": maximum}


def gerber(bundle, specification):
    filename, title = specification
    source = bundle.read(filename)
    text = source.decode("utf-8")
    require(
        f"G04 Layer: {title}*" in text.splitlines() and text.rstrip().endswith("M02*"),
        f"{filename} lacks the expected native header or terminator",
    )
    features = GerberFile.from_string(text, filename=Path(filename)).objects
    require(features, f"{filename} has no Gerber geometry")
    return features, {
        "filename": filename,
        "sha256": sha(source),
        "objects": len(features),
    }


def route_lines(features, board, layer):
    plotted = [row.converted(MM) for row in features if isinstance(row, Line)]
    origin = board["origin"]

    def point(row, end):
        return tuple(
            (row[end + axis] - origin["offset" + axis]) * float(_MIL_MM)
            for axis in "XY"
        )

    count = 0
    for row in board["lines"]:
        if row["Layer"] != layer:
            continue
        start, finish = point(row, "Start"), point(row, "End")
        width = row["LineWidth"] * float(_MIL_MM)
        require(
            any(
                abs(MM(obj.aperture.diameter, obj.aperture.unit) - width) <= 0.00005
                and min(
                    max(math.dist(start, obj.p1), math.dist(finish, obj.p2)),
                    max(math.dist(start, obj.p2), math.dist(finish, obj.p1)),
                )
                <= 0.002
                for obj in plotted
                if hasattr(obj.aperture, "diameter")
            ),
            f"Missing routed {row['Net']} centerline in layer {layer}: {row['PrimitiveId']}",
        )
        count += 1
    return count


def films(archive, manifest, board):
    report, shapes = {}, {}
    with ZipFile(io.BytesIO(archive.read("gerber.zip"))) as gerbers:
        require(
            len(set(gerbers.namelist())) == len(gerbers.namelist()),
            "Duplicate native Gerber ZIP entry",
        )
        for side, layer in (("top", 1), ("bottom", 2)):
            native = {}
            for role, spec in _FILMS[side].items():
                features, native[role] = gerber(gerbers, spec)
                if role == "copper":
                    shapes[side] = route_lines(features, board, layer)
            outline, native["outline"] = gerber(gerbers, _OUTLINE)
            outline_vertices = [
                point
                for obj in outline
                if isinstance(obj, Line)
                for point in (obj.p1, obj.p2)
            ]
            require(outline_vertices, "Missing native board profile edges")
            source = [
                value
                for value in board["outline"][0]["path"]
                if isinstance(value, (int, float))
            ]
            origin = board["origin"]
            expected_bounds = tuple(
                (operation(source[axis::2]) - origin["offset" + key]) * float(_MIL_MM)
                for operation in (min, max)
                for axis, key in enumerate("XY")
            )
            x, y = zip(*outline_vertices, strict=True)
            actual_bounds = min(x), min(y), max(x), max(y)
            require(
                all(
                    abs(a - b) <= 0.001
                    for a, b in zip(actual_bounds, expected_bounds, strict=True)
                ),
                "Native Gerber board profile dimensions differ",
            )
            for role, metadata in native.items():
                require(
                    manifest["films"][side][role] == metadata,
                    f"{side} {role} film manifest differs",
                )
            svg = ElementTree.fromstring(archive.read(side + ".svg"))
            groups = {element.attrib.get("id") for element in svg.iter()}
            require(
                {f"l-{side}-{kind}" for kind in ("copper", "mask", "silk", "paste")}
                | {"l-mechanical-outline", "l-drill-0", "l-drill-1"}
                <= groups,
                f"{side} SVG omits a required group",
            )
            report[side] = native

        expected = board_drills(board)
        pth = drills(gerbers.read("Drill_PTH_Through.DRL"), "PLATED")
        npth = drills(gerbers.read("Drill_NPTH_Through.DRL"), "NON_PLATED")
        via = drills(gerbers.read("Drill_PTH_Through_Via.DRL"), "PLATED")
        require(
            set(via) <= set(pth),
            "Native via drill file differs from combined plated drills",
        )
        drill_report = {
            role: match_drills(actual, target, role)
            for role, actual, target in zip(
                ("plated", "non_plated", "via"), (pth, npth, via), expected, strict=True
            )
        }
    require(
        manifest["drills"]
        == {role: drill_report[role]["count"] for role in ("plated", "non_plated")},
        "Manifest drill counts differ from the native Excellon data",
    )
    return {"films": report, "matched_route_segments": shapes, "drills": drill_report}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--variant", type=Path, required=True)
    args = parser.parse_args()
    variant = json.loads(args.variant.read_bytes())
    with ZipFile(args.archive) as archive:
        manifest, board = bind(
            archive, args.candidate.resolve(), args.project.resolve(), variant
        )
        output = {
            "status": "verified",
            "archive_sha256": sha(args.archive.read_bytes()),
            "binding": manifest["binding"],
            "assembly": assembly(archive, board, variant),
            **films(archive, manifest, board),
        }
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
