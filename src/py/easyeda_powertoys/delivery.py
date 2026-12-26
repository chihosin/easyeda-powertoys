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
    docs = read_documents(next((manifest.parent / "pcb").glob("*.epcb2")))
    return _bound_report(manifest, proof, films, design_digest(docs))


def _bound_report(manifest, proof, films, design_sha256):
    from .eprj3 import decode

    receipt = verified(decode((films / "receipt.json").read_bytes()), "native-films/2")
    report = proof["report"]
    if not (
        proof["summary"]["status"] in ("passed", "warnings")
        and proof["sha256"] == receipt["check_sha256"]
        and report["project_sha256"]
        == receipt["project_sha256"]
        == project_digest(manifest)
        and report["design_sha256"] == design_sha256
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


def _drill_error(a, b):
    if isinstance(a, tuple):
        return math.dist(a, b)
    if a.plated != b.plated or len(a.ends) != len(b.ends):
        return math.inf
    axis = min(
        max(math.dist(p, q) for p, q in zip(a.ends, ends, strict=True))
        for ends in (b.ends, b.ends[::-1])
    )
    return max(abs(a.diameter - b.diameter), axis)


def _match_operations(expected, observed, tolerance, *, unique_sources=False):
    from collections import defaultdict, deque

    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("Invalid drill tolerance")
    if len(expected) != len(observed):
        raise ValueError(f"Drill count {len(observed)}, expected {len(expected)}")

    formats = {
        isinstance(hit, tuple) for group in (expected, observed) for hit in group
    }
    if len(formats) > 1:
        raise ValueError("Drill extents and physical operations cannot be mixed")

    def cell(hit):
        x, y = (
            hit[:2]
            if isinstance(hit, tuple)
            else tuple(sum(v) / len(v) for v in zip(*hit.ends))
        )
        return math.floor(x / step), math.floor(y / step)

    step = max(tolerance + 1e-12, 1e-9)
    bins = defaultdict(list)
    for j, hit in enumerate(observed):
        bins[cell(hit)].append(j)
    edges = []
    owner = {}
    assigned = {}
    for i, hole in enumerate(expected):
        x, y = cell(hole)
        nearby = [
            j
            for u in range(x - 1, x + 2)
            for v in range(y - 1, y + 2)
            for j in bins.get((u, v), ())
        ]
        distances = sorted((_drill_error(hole, observed[j]), j) for j in nearby)
        edges.append([j for error, j in distances if error <= tolerance + 1e-12])
        queue = deque([i])
        parent = {}
        while queue:
            current = queue.popleft()
            for j in edges[current]:
                if j in parent:
                    continue
                parent[j] = current
                if j not in owner:
                    while True:
                        k = parent[j]
                        old = assigned.get(k)
                        owner[j] = k
                        assigned[k] = j
                        if old is None:
                            break
                        j = old
                    queue.clear()
                    break
                queue.append(owner[j])
        if i not in assigned:
            nearest = min(observed, key=lambda h: _drill_error(hole, h))
            raise ValueError(f"Drill mismatch {hole} / {nearest}")
    if unique_sources:
        # Alternating cycles admit another assignment of the same physical hits.
        from graphlib import CycleError, TopologicalSorter

        alternatives = {
            i: {owner[j] for j in choices if owner[j] != i}
            for i, choices in enumerate(edges)
        }
        try:
            TopologicalSorter(alternatives).prepare()
        except CycleError as error:
            raise ValueError(
                f"Drill source ambiguity {[expected[i].source for i in error.args[1]]}"
            ) from error
    return [observed[assigned[i]] for i in range(len(expected))]


def match_drills(expected, observed, tolerance=0.003):
    """Match physical operations one-to-one. Legacy extent tuples compare extents only."""
    matches = _match_operations(expected, observed, tolerance)
    return {
        "count": len(expected),
        "maximum_mm": max(
            (_drill_error(a, b) for a, b in zip(expected, matches, strict=True)),
            default=0,
        ),
    }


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


def _pre_drill_copper(board, layer):
    """Include complete lands even where an unplated drill later removes the copper."""
    from shapely import Point, union_all

    from .geometry import stroke

    return union_all(
        [p.land(layer) for p in board.pads if layer in p.layers]
        + [stroke(t) for t in board.traces if t.layer == layer]
        + [
            Point(v.at).buffer(v.diameter / 2)
            for v in board.vias
            if layer not in v.unused
        ]
        + [g for _, l, g in board.zones if l == layer]
    )


def review(manifest, check, films, *, dnp=(), mechanical=(), variant=None):
    """Return measurements and discrepancies. No implicit fabrication approval."""
    from .eprj3 import Project, decode
    from .fab import FabView

    project = Project.read(manifest)
    proof = verified(decode(check.read_bytes()), "native-check/2")
    view = FabView.from_project(project)
    result = _review(
        project, proof, films, view, dnp, mechanical, strict=False, variant=variant
    )
    result["project_sha256"] = project.digest
    return result


def _review(project, proof, films, view, dnp, mechanical, *, strict, variant):
    from shapely import Point, Polygon

    from . import EasyEDAError
    from .artwork import (
        _view_drills,
        aperture_map,
        drill_operations,
        film_geometry,
        inner_copper,
        overlap_patches,
    )
    from .copper import CopperBoard, Design
    from .geometry import stroke
    from .native import _require_clean_copper
    from .native_films import _DRILL_FILMS, _LAYER_FILMS
    from .quality import artwork_pad_notches

    pcb = project.board().pcb
    d = Design._from_stream(project.streams[pcb.atoms[0].path])
    report = _bound_report(project.manifest, proof, films, design_digest(d.docs))
    if project.digest != report["project_sha256"]:
        raise ValueError("Changed review project")
    board = CopperBoard.from_report(d, report)
    if strict:
        _require_clean_copper(proof, board)
    archive = films / "gerber.zip"
    drills = _view_drills(view)
    with ZipFile(archive) as z:
        names = z.namelist()
        if len(names) != len(set(names)):
            raise ValueError("Duplicate film in archive")
    result = {
        "assembly": assembly(d, report, films, dnp=dnp, mechanical=mechanical),
        "drills": {
            k: match_drills(v, drill_operations(archive, k))
            for k, v in drills.items()
            if v or _DRILL_FILMS[k][0] in names
        },
        "layers": {},
    }
    excluded = set()
    if variant is not None:
        from .assembly import apply_variant, read_assembly

        parts = apply_variant(read_assembly(project), variant)
        excluded = set(result["assembly"]["dnp"] + result["assembly"]["mechanical"])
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
        omitted = {k for k in targets if k.rpartition(".")[0] in excluded}
        paste = images.get("paste", Polygon())
        if targets and not omitted and "paste" not in images:
            raise KeyError(f"Missing paste on {side}")
        expected = _pre_drill_copper(board, layer)
        overlap = (
            images["silk"].intersection(images["mask"]) if "silk" in images else None
        )
        result["layers"][side] = {
            "pad_notches": artwork_pad_notches(board, layer, images["copper"]),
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
            "stencil": aperture_map(paste, targets, omitted=omitted)
            if targets
            else None,
        }
    if variant is not None:
        result["variant"] = variant_review(result, parts)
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

    def __init__(self, conflicts, *, review=None):
        self.review = review
        self.conflicts = conflicts
        super().__init__(
            "Copper, stencil or legend conflict on " + ", ".join(conflicts)
        )


def require_clean_layers(layers):
    """Collect conflicts on all sides before refusing a strict artwork review."""
    if conflicts := _layer_conflicts(layers):
        raise ArtworkConflict(conflicts)


def _layer_conflicts(layers):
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
            if stencil.get("unexpected"):
                issues["stencil_unexpected"] = stencil["unexpected"]
        if issues:
            conflicts[side] = issues
    return conflicts


def _check_registered(view, layer, actual, name):
    from gerbonara import GerberFile

    from .artwork import gerber_geometry
    from .fab.films import write_gerber

    generated = GerberFile.from_string(write_gerber(view, layer))
    expected = gerber_geometry(generated, arc_error=0.0001)
    if (
        expected.difference(actual.buffer(0.003)).area
        or actual.difference(expected.buffer(0.003)).area
    ):
        raise ValueError("Film mismatch: " + name)


def _check_layer_results(result, view, films, silk_font, font_hash, minimum_silk_iou):
    """Keep measured surfaces and lettering together on strict review failure."""
    conflicts = _layer_conflicts(result["layers"])
    labels = []
    unsupported = list(view.silk_issues)
    if silk_font:
        from .artwork import film_geometry
        from .fab.typeface import silk_match

        for side, layer in (("top", "TOP_SILK"), ("bottom", "BOT_SILK")):
            targets = [x for x in view.layers.get(layer, ()) if x.kind == "silk_target"]
            if not targets:
                continue
            # _review omits missing and empty films from the measured areas.
            if "silk" not in result["layers"][side]["areas"]:
                unsupported.extend(
                    {
                        "side": side,
                        "id": item.source,
                        "text": item.label,
                        "reason": "Missing or empty silk film",
                    }
                    for item in targets
                )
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
        if not labels and not unsupported and not conflicts:
            raise ValueError("No board labels for the supplied font")
        if hashlib.sha256(silk_font.read_bytes()).hexdigest() != font_hash:
            raise ValueError("Silk font changed during review")
    if silk_font or unsupported:
        result["silk"] = {
            "sha256": font_hash,
            "labels": labels,
            "unsupported": unsupported,
        }
        if unsupported or any(row["iou"] < minimum_silk_iou for row in labels):
            conflicts["silk"] = result["silk"]
    if conflicts:
        raise ArtworkConflict(conflicts, review=result)


def checked_artwork(
    project,
    check,
    films,
    *,
    dnp,
    mechanical,
    silk_font=None,
    minimum_silk_iou=None,
    variant=None,
):
    """Return verified production members for a checked two-layer project.

    Only the real native legend is delivered. Newstroke cannot qualify Pro text.
    Compare mask/paste openings and profile independently of copper coverage.
    """
    from .artwork import gerber_geometry
    from .eprj3 import decode
    from .fab import FabView
    from .fab.films import artwork_layers
    from .native import compare_connections, drc_passed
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
        or not drc_passed(drc)
        or compare_connections(report)["differences"]
        or {s.uuid for s in board.sheets} != report["sheets"].keys()
        or any(
            e["type"] != "warn"
            for page in report["sheets"].values()
            for e in page["erc"]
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
    view = FabView._from_project(project, silk_font=silk_font, review_silk=True)
    if view.diagnostics:
        raise ValueError(view.diagnostics[0])
    result = _review(
        project, proof, films, view, dnp, mechanical, strict=True, variant=variant
    )
    _check_layer_results(result, view, films, silk_font, font_hash, minimum_silk_iou)
    for side, key in (("top", "TOP_PASTE_MASK"), ("bottom", "BOT_PASTE_MASK")):
        stencil = result["layers"][side]["stencil"]
        if stencil and stencil["omitted"]:
            omitted = set(stencil["omitted"])
            view.layers[key] = [
                item
                for item in view.layers.get(key, ())
                if item.kind != "opening"
                or "/" not in item.source
                or f"{item.source.split('/', 1)[0]}.{item.pin}" not in omitted
            ]
            if not view.layers[key] and result["layers"][side]["areas"].get("paste"):
                raise ValueError(f"Unexpected paste on {side}")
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
                _check_registered(
                    view, layer, gerber_geometry(film, arc_error=0.0001), spec[0]
                )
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


def orientation_review(
    parts, *, legend, masks, placements, cpl, tolerance, angle_tolerance
):
    """Register drawing templates to real board-space legend and two normalized pose maps."""
    from shapely import get_parts
    from shapely.affinity import translate

    from ._assembly_geometry import transform
    from ._assessment import assessment, dimension

    dimension(tolerance)
    dimension(angle_tolerance)
    rows, missing, excluded = [], [], []
    for part in parts:
        ref = part["ref"]
        layer = part.get("layer")
        base = {"check": "orientation", "objects": [ref], "layer": layer}
        if part.get("fit") == "dnp":
            excluded.append(dict(base, reason="dnp"))
            continue
        if (
            not all(
                part.get(k)
                for k in (
                    "part",
                    "package",
                    "revision",
                    "role",
                    "pin",
                    "body",
                    "region",
                    "template",
                )
            )
            or layer not in (1, 2)
            or part.get("angle") is None
            or part.get("center") is None
            or part.get("minimum_iou") is None
            or legend.get(layer) is None
            or masks.get(layer) is None
        ):
            missing.append(dict(base, reason="drawing or registered films unavailable"))
            continue
        limit = dimension(part["minimum_iou"], positive=True)
        if limit > 1:
            raise ValueError("Invalid template IoU")
        region, body, template = [
            transform(part[k], layer, part["angle"], part["center"])
            for k in ("region", "body", "template")
        ]
        wrong = [
            transform(r, layer, part["angle"], part["center"])
            for r in part.get("wrong_regions", ())
        ]
        matches = []
        for g in get_parts(legend[layer]):
            if not region.covers(g) and not any(r.covers(g) for r in wrong):
                continue
            shape = translate(
                template,
                g.centroid.x - template.centroid.x,
                g.centroid.y - template.centroid.y,
            )
            iou = shape.intersection(g).area / shape.union(g).area
            if iou >= limit:
                matches.append(
                    {
                        "iou": iou,
                        "wrong": not region.covers(g),
                        "bounds": g.bounds,
                        "visible_mm2": g.difference(body).area,
                        "opening_mm": g.distance(masks[layer]),
                    }
                )
        mark = "missing"
        if len(matches) > 1:
            mark = "ambiguous"
        elif matches:
            mark = (
                "wrong"
                if matches[0]["wrong"]
                else "hidden"
                if matches[0]["visible_mm2"] == 0
                else "masked"
                if matches[0]["opening_mm"] <= dimension(part.get("minimum_mask", 0))
                else "visible"
            )
        differences = []
        incomplete = False
        for key, poses, offset in (
            ("native", placements, 0),
            ("cpl", cpl, part.get("offset")),
        ):
            pose = poses.get(ref)
            if (
                not pose
                or offset is None
                or not pose.get("pin")
                or any(pose.get(k) is None for k in ("angle", "center", "layer"))
            ):
                incomplete = True
                missing.append(
                    dict(
                        base,
                        reason=f"missing {key} pose, marked pin or zero correction",
                    )
                )
                continue
            angle = math.remainder(pose["angle"] - part["angle"] - offset, 360)
            distance = math.dist(pose["center"], part["center"])
            if (
                not math.isfinite(angle)
                or not math.isfinite(distance)
                or any(
                    field in pose and pose[field] != part[field]
                    for field in ("part", "package", "revision")
                )
                or pose["pin"] != part["pin"]
                or pose["layer"] != layer
                or abs(angle) > angle_tolerance
                or distance > tolerance
            ):
                differences.append(
                    {
                        "source": key,
                        "angle_deg": angle,
                        "distance_mm": distance,
                        "pin": pose["pin"],
                        "layer": pose["layer"],
                    }
                )
        rows.append(
            dict(
                base,
                part=part["part"],
                revision=part["revision"],
                role=part["role"],
                mark=mark,
                matches=matches,
                differences=differences,
                offset=part.get("offset"),
                status="failed"
                if differences or mark in ("missing", "wrong", "hidden", "masked")
                else "unresolved"
                if mark == "ambiguous" or incomplete
                else "measured",
            )
        )
    return assessment(
        "registered native legend and supplied poses",
        [p["ref"] for p in parts],
        rows,
        unresolved=missing,
        excluded=excluded,
    )
