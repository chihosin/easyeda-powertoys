"""Evidence-bound review of native exports, independent of external routing jobs."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from zipfile import ZipFile

from .assembly_tables import distance_mm, native_table
from .native import design_digest, project_digest, read_documents, verified


def verify_bundle(manifest: Path, check: Path, films: Path):
    from .eprj3 import decode

    proof = verified(decode(check.read_bytes()), "native-check/2")
    receipt = verified(decode((films / "receipt.json").read_bytes()), "native-films/2")
    report = proof["report"]
    if not (
        proof["summary"]["status"] in ("passed", "warnings")
        and proof["sha256"] == receipt["check_sha256"]
        and report["project_sha256"]
        == receipt["project_sha256"]
        == project_digest(manifest)
        and report["design_sha256"]
        == design_digest(
            read_documents(next((manifest.parent / "pcb").glob("*.epcb2")))
        )
        and set(receipt["files"])
        in (
            {"gerber.zip", "bom.csv", "placements.csv"},
            {"gerber.zip", "bom.csv", "placements.csv", "ipc.xml"},
        )
        and all(report[k] == receipt["target"][k] for k in ("project", "board", "pcb"))
    ):
        raise ValueError("Unbound project or export")
    for name, expected in receipt["files"].items():
        if hashlib.sha256((films / name).read_bytes()).hexdigest() != expected:
            raise ValueError("Changed export " + name)
    if "ipc.xml" in receipt["files"]:
        from .fab.ipc2581 import read_ipc2581

        read_ipc2581((films / "ipc.xml").read_bytes(), revision="C")
    return report


def match_drills(expected, observed, tolerance=0.003):
    if len(expected) != len(observed):
        raise ValueError(f"Drill count {len(observed)}, expected {len(expected)}")
    remaining = list(observed)
    errors = []
    for hole in expected:
        match = min(remaining, key=lambda h: math.dist(h, hole))
        error = math.dist(match, hole)
        if not math.isfinite(error) or error > tolerance:
            raise ValueError(f"Drill mismatch {hole} / {match}")
        errors.append(error)
        remaining.remove(match)
    return {"count": len(expected), "maximum_mm": max(errors, default=0)}


def assembly(design, report, films, *, dnp, mechanical):
    from .design import MIL, records

    dnp = set(dnp)
    mechanical = set(mechanical)
    props = {
        v["props"]["Designator"]: v["props"]
        for v in report["pcbNetlist"]["components"].values()
    }
    excluded = {ref for ref, v in props.items() if v["Add into BOM"] == "no"}
    if (
        dnp & mechanical
        or excluded != dnp | mechanical
        or set(design.parts) != props.keys()
    ):
        raise ValueError(f"Variant must account for BOM exclusions: {sorted(excluded)}")
    bom = native_table(
        (films / "bom.csv").read_bytes(),
        {"Designator", "Quantity", "Supplier Part", "Footprint"},
    )
    refs = []
    for row in bom:
        names = row["Designator"].split(",")
        if len(names) != int(row["Quantity"]):
            raise ValueError("Incorrect BOM quantity")
        for ref in names:
            if row["Supplier Part"] != (props[ref].get("Supplier Part") or ""):
                raise ValueError("Supplier mismatch " + ref)
        refs.extend(names)
    if sorted(refs) != sorted(set(props) - excluded):
        raise ValueError("BOM coverage mismatch")
    placements = native_table(
        (films / "placements.csv").read_bytes(),
        {"Designator", "Ref X", "Ref Y", "Rotation", "Layer", "Footprint", "SMD"},
    )
    if sorted(r["Designator"] for r in placements) != sorted(props):
        raise ValueError("Placement coverage mismatch")
    ((_, canvas),) = records(design.doc, "CANVAS")
    footprints = {p["Designator"]: p["Footprint"]["name"] for p in report["components"]}
    for row in placements:
        ref = row["Designator"]
        obj = design.parts[ref][1]
        if (
            row["Layer"] != {1: "T", 2: "B"}[obj["layerId"]]
            or not abs(math.remainder(float(row["Rotation"]) - obj["angle"], 360))
            <= 0.011
            or row["Footprint"] != footprints[ref]
        ):
            raise ValueError("Side, rotation or footprint mismatch " + ref)
        for axis in "XY":
            if (
                abs(
                    distance_mm(row["Ref " + axis])
                    - (obj[axis.lower()] - canvas["origin" + axis]) * MIL
                )
                > 0.00056
            ):
                raise ValueError("Placement origin mismatch " + ref)
    return {
        "bom": bom,
        "placements": [r for r in placements if r["Designator"] not in excluded],
        "missing_supplier": [r["Designator"] for r in bom if not r["Supplier Part"]],
        "dnp": sorted(dnp),
        "mechanical": sorted(mechanical),
    }


def review(manifest, check, films, *, dnp=(), mechanical=()):
    """Return measurements and discrepancies. No implicit fabrication approval."""
    from shapely import Point, union_all

    from . import EasyEDAError
    from .artwork import (
        aperture_map,
        drill_geometry,
        film_geometry,
        inner_copper,
        overlap_patches,
    )
    from .copper import CopperBoard, Design
    from .design import MIL, records
    from .geometry import stroke
    from .native_films import _DRILL_FILMS, _LAYER_FILMS

    report = verify_bundle(manifest, check, films)
    d = Design(read_documents(next((manifest.parent / "pcb").glob("*.epcb2"))))
    board = CopperBoard.from_report(d, report)
    archive = films / "gerber.zip"
    vias = [(*v.at, v.drill, v.drill) for v in board.vias]
    drills = {"via_subset": vias, "plated": list(vias), "non_plated": []}
    for p in board.pads:
        if p.hole.is_empty:
            continue
        x, y, u, v = p.hole.bounds
        drills["plated" if p.plated else "non_plated"].append(
            ((x + u) / 2, (y + v) / 2, u - x, v - y)
        )
    for _, r in records(d.doc, "FILL"):
        if r["layerId"] == 12:
            ((_, x, y, radius),) = r["path"]
            drills["non_plated"].append(
                (x * MIL, -y * MIL, 2 * radius * MIL, 2 * radius * MIL)
            )
    with ZipFile(archive) as z:
        names = z.namelist()
        if len(names) != len(set(names)):
            raise ValueError("Duplicate film in archive")
    result = {
        "assembly": assembly(d, report, films, dnp=dnp, mechanical=mechanical),
        "drills": {
            k: match_drills(v, drill_geometry(archive, k))
            for k, v in drills.items()
            if v or _DRILL_FILMS[k][0] in names
        },
        "layers": {},
    }
    inner = inner_copper(archive, board.layers)
    for layer in board.layers:
        side = {1: "top", 2: "bottom"}.get(layer, f"inner_{layer}")
        images = {"copper": inner[layer]} if layer in inner else {}
        for k, (name, _) in _LAYER_FILMS.get(side, {}).items():
            if name not in names:
                continue
            try:
                images[k] = film_geometry(archive, side, k)
            except EasyEDAError as exc:
                if k not in {"silk", "paste"} or "no graphical objects" not in str(exc):
                    raise
        if "copper" not in images:
            raise ValueError(f"Missing copper on {side}")
        metal = images["copper"].buffer(0.003)
        vias = [v for v in board.vias if layer not in v.unused]
        targets = {
            f"{p.ref}.{p.pin}": p.land(layer)
            for p in board.pads
            if layer not in inner and p.pin and p.layers == (layer,)
        }
        # Compare the pre-drill film with complete lands, including unnumbered
        # and plated mechanical pads, and the actual saved pours.
        expected = union_all(
            [p.land(layer) for p in board.pads if layer in p.layers]
            + [stroke(t) for t in board.traces if t.layer == layer]
            + [Point(v.at).buffer(v.diameter / 2) for v in vias]
            + [g for _, l, g in board.zones if l == layer]
        )
        overlap = (
            images["silk"].intersection(images["mask"]) if "silk" in images else None
        )
        result["layers"][side] = {
            "copper_missing_mm2": expected.difference(metal).area,
            "copper_extra_mm2": images["copper"]
            .difference(expected.buffer(0.003))
            .area,
            "areas": {k: g.area for k, g in images.items()},
            "missing_traces": [
                t.primitive_id
                for t in board.traces
                if t.layer == layer and not metal.covers(stroke(t))
            ],
            "missing_vias": [
                v.primitive_id
                for v in vias
                if not metal.covers(Point(v.at).buffer(v.diameter / 2))
            ],
            "missing_pads": [k for k, g in targets.items() if not metal.covers(g)],
            "silk_mask_overlap": overlap.area if overlap is not None else None,
            **(
                {"silk_mask_hits": overlap_patches(overlap)}
                if overlap is not None and overlap.area
                else {}
            ),
            "stencil": aperture_map(images["paste"], targets) if targets else None,
        }
    return result


def overlay(before, after):
    """Return a board-space SVG. Grey is common, red removed and blue added."""
    from shapely import union_all

    if before.is_empty or after.is_empty or not before.is_valid or not after.is_valid:
        raise ValueError("Invalid comparison geometry")
    left, top, right, bottom = union_all([before, after]).bounds
    width, height = right - left, bottom - top
    shapes = []
    for geometry, color in [
        (before.intersection(after), "#677783"),
        (before.difference(after), "#d34335"),
        (after.difference(before), "#2474de"),
    ]:
        if not geometry.is_empty:
            shapes.append(
                geometry.svg(scale_factor=0.001, fill_color=color)
                if geometry.geom_type in ("MultiPolygon", "Polygon")
                else geometry.svg(scale_factor=0.001)
            )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{left} {top} {width} {height}" width="{width}mm" height="{height}mm">'
        + "".join(shapes)
        + "</svg>"
    )


class ArtworkConflict(ValueError):
    """Native film conflicts. No manufacturing members were approved."""

    def __init__(self, conflicts):
        self.conflicts = conflicts
        super().__init__(
            "Copper, stencil or legend conflict on " + ", ".join(conflicts)
        )


def require_clean_layers(layers):
    """Collect conflicts on all sides before refusing a strict artwork review."""
    conflicts = {}
    for side, findings in layers.items():
        issues = {
            key: findings[key]
            for key in (
                "missing_traces",
                "missing_pads",
                "missing_vias",
                "copper_missing_mm2",
                "copper_extra_mm2",
                "silk_mask_overlap",
            )
            if findings[key]
        }
        if findings.get("silk_mask_hits"):
            issues["silk_mask_hits"] = findings["silk_mask_hits"]
        stencil = findings["stencil"]
        if stencil:
            for key in ("shared", "missing"):
                if stencil[key]:
                    issues["stencil_" + key] = stencil[key]
        if issues:
            conflicts[side] = issues
    if conflicts:
        raise ArtworkConflict(conflicts)


def checked_artwork(
    project, check, films, *, dnp, mechanical, silk_font=None, minimum_silk_iou=None
):
    """Return verified production members for a checked two-layer project.

    Only the real native legend is delivered. Newstroke cannot qualify Pro text.
    Compare mask/paste openings and profile independently of copper coverage.
    """
    from gerbonara import GerberFile

    from .artwork import gerber_geometry
    from .eprj3 import decode
    from .fab import FabView
    from .fab.films import artwork_layers, write_gerber
    from .native import compare_connections
    from .native_films import (
        _DRILL_FILMS,
        _LAYER_FILMS,
        _OUTLINE,
        _check_outline,
        _gerber,
    )
    from .stackup import Stackup

    proof = verified(decode(check.read_bytes()), "native-check/2")
    report = proof["report"]
    board = project.board()
    summary = proof["summary"]
    drc = report["drc"]
    if (
        board.title != report["board"]
        or board.pcb.uuid != report["pcb"]
        or project.files != proof["files"]
        or project.digest != report["project_sha256"]
        or summary["status"] not in ("passed", "warnings")
        or summary["pcb_drc"] != 0
        or drc["state"] != "passed"
        or drc["violations"]
        or drc["totalCount"] != 0
        or drc["failedItems"] != 0
        or not drc["groups"]
        or any(g["count"] != 0 for g in drc["groups"])
        or compare_connections(report)["differences"]
        or {s.uuid for s in board.sheets} != report["sheets"].keys()
        or any(
            e["type"] != "warn"
            for page in report["sheets"].values()
            for e in page["erc"]
        )
        or any(
            summary["geometry"][k]
            for k in ("shorts", "disconnected", "open_ends", "isolated_fills")
        )
    ):
        raise ValueError("Incomplete or failing native check")
    stack = Stackup.read(
        [(a.header, a.body) for a in board.pcb.atoms], report["stackup"]
    )
    if stack.layers != (1, 2):
        raise ValueError("Physical review of inner layers is required before release")
    if silk_font is not None or minimum_silk_iou is not None:
        if (
            silk_font is None
            or type(minimum_silk_iou) not in (int, float)
            or not 0 < minimum_silk_iou <= 1
        ):
            raise ValueError("Supply silk font and minimum IoU in (0, 1] together")
        silk_font = Path(silk_font)
    font_hash = (
        hashlib.sha256(silk_font.read_bytes()).hexdigest() if silk_font else None
    )
    view = FabView._from_project(project, silk_font=silk_font)
    if view.diagnostics:
        raise ValueError(view.diagnostics[0])
    result = review(project.manifest, check, films, dnp=dnp, mechanical=mechanical)
    require_clean_layers(result["layers"])
    if silk_font:
        from .artwork import film_geometry
        from .fab.typeface import silk_match

        labels = []
        for side, layer in (("top", "TOP_SILK"), ("bottom", "BOT_SILK")):
            targets = [x for x in view.layers.get(layer, ()) if x.kind == "silk_target"]
            if not targets:
                continue
            ink = film_geometry(films / "gerber.zip", side, "silk")
            for item in targets:
                labels.append(
                    {
                        "side": side,
                        "id": item.source,
                        "text": item.label,
                        **silk_match(item.paths, ink),
                    }
                )
        if not labels:
            raise ValueError("No board labels for the supplied font")
        if hashlib.sha256(silk_font.read_bytes()).hexdigest() != font_hash:
            raise ValueError("Silk font changed during review")
        result["silk"] = {"sha256": font_hash, "labels": labels}
    specs = {
        spec[0].rsplit(".", 1)[1]: spec
        for side in _LAYER_FILMS.values()
        for spec in side.values()
    }
    specs["GM1"] = _OUTLINE
    files = {}
    with ZipFile(films / "gerber.zip") as z:
        for layer in artwork_layers(view, stack.layers):
            spec = specs[layer.extension]
            film, _ = _gerber(z, spec)
            if layer.role == "BOARD_OUTLINE":
                _check_outline(film)
            if layer.role in ("SOLDERMASK", "PASTEMASK", "BOARD_OUTLINE"):
                generated = GerberFile.from_string(write_gerber(view, layer))
                expected = gerber_geometry(generated, arc_error=0.0001)
                actual = gerber_geometry(film, arc_error=0.0001)
                if (
                    expected.difference(actual.buffer(0.003)).area
                    or actual.difference(expected.buffer(0.003)).area
                ):
                    raise ValueError("Film mismatch: " + spec[0])
            files[spec[0]] = z.read(spec[0])
        for kind, data in result["drills"].items():
            if kind != "via_subset" and data["count"]:
                filename = _DRILL_FILMS[kind][0]
                files[filename] = z.read(filename)
        permitted = {name for name, _ in specs.values()} | {
            name for name, _ in _DRILL_FILMS.values()
        }
        extras = [
            name
            for name in z.namelist()
            if name not in permitted
            and name.lower().endswith(
                (".drl", ".gtl", ".gbl", ".gbr", ".gko", ".g1", ".g2")
            )
        ]
        if extras:
            raise ValueError(f"Unexpected films {extras}")
    if silk_font and any(row["iou"] < minimum_silk_iou for row in labels):
        raise ArtworkConflict({"silk": result["silk"]})
    return result, files


def variant_review(films, parts):
    """Compare review() with apply_variant() without applying process decisions.

    Only numbered, single-layer pad targets in the native stencil map are
    classified. Custom paste graphics and mounting slots need separate review.
    """
    assembly_data = films["assembly"]
    mechanical = set(assembly_data["mechanical"])
    dnp = set(assembly_data["dnp"])
    rows = [
        (ref, row["Supplier Part"])
        for row in assembly_data["bom"]
        for ref in row["Designator"].split(",")
    ]
    suppliers = dict(rows)
    by_ref = {p.ref: p for p in parts}
    if (
        len(by_ref) != len(parts)
        or len(rows) != len(suppliers)
        or dnp & mechanical
        or (dnp | mechanical) & suppliers.keys()
        or (dnp | mechanical | suppliers.keys()) != by_ref.keys()
        or {p.ref for p in parts if p.fit == "dnp"} != dnp
    ):
        raise ValueError("Variant and native BOM coverage differ")
    groups = {key: [] for key in ("smt", "manual", "dnp", "mechanical")}
    fits = {}
    missing = []
    differences = []
    for ref, p in sorted(by_ref.items()):
        if (
            p.fit not in ("smt", "manual", "dnp")
            or ref in mechanical
            and p.fit != "manual"
        ):
            raise ValueError(f"Unexpected assembly choice for {ref}")
        fit = "mechanical" if ref in mechanical else p.fit
        fits[ref] = fit
        groups[fit].append(ref)
        if ref not in suppliers:
            continue
        code = suppliers[ref]
        if not code and not p.lcsc:
            missing.append(ref)
        elif code != p.lcsc:
            if code and p.lcsc:
                raise ValueError(f"Conflicting native and LCSC codes for {ref}")
            differences.append({"ref": ref, "lcsc": p.lcsc, "native": code})
    paste = []
    for side, layer in films["layers"].items():
        stencil = layer["stencil"]
        if stencil is None:
            continue
        for target, row in sorted(stencil["targets"].items()):
            ref, _, pin = target.rpartition(".")
            if ref not in fits or not pin:
                raise ValueError(f"Unresolved stencil target {target}")
            if fits[ref] != "smt" and row["windows"]:
                paste.append(
                    {
                        "side": side,
                        "target": target,
                        "fit": fits[ref],
                        "windows": list(row["windows"]),
                    }
                )
    return {
        "groups": groups,
        "non_smt_paste": paste,
        "missing_both": missing,
        "supplier_differences": differences,
    }
