"""Lower captured EasyEDA geometry through the fabrication view."""

from __future__ import annotations

import json
import tempfile
from collections import Counter
from html import escape
from pathlib import Path
from typing import NamedTuple

from ._desktop import EasyEDAError
from .fab import FabView, Item
from .fab.paths import MIL, Pose, Vertex, aperture, native_path
from .fab.svg import write_svg_board
from .footprint_holes import Slot, _read_footprint, footprint_openings, slots
from .layout import _number, _plain_ring, _rotation, _rows


def _source(snapshot: dict):
    for key, row in _rows(snapshot, "source_records").items():
        kind, source_id = json.loads(key)
        yield kind, source_id, row


def _valid_hole(hole: object) -> bool:
    if not isinstance(hole, list) or len(hole) not in (2, 3):
        return False
    kind, *dimensions = hole
    if not all(_number(n) and n > 0 for n in dimensions):
        return False
    return (kind == "ROUND" and len(dimensions) == 1) or (
        kind == "SLOT" and len(dimensions) == 2 and dimensions[1] >= dimensions[0]
    )


def _pad_drill(geometry: dict) -> bool:
    return (
        _valid_hole(geometry.get("hole"))
        and all(
            _number(geometry.get(key)) for key in ("hole_x", "hole_y", "hole_rotation")
        )
        and geometry["hole_x"] == geometry["hole_y"] == 0
        and type(geometry.get("plated")) is bool
    )


def _verified_pad_geometry(pad: dict, detail: dict, saved: dict) -> tuple[dict, bool]:
    """Use the physical PAD definition to corroborate a flattened drill reading."""
    if "hole" not in saved:
        return (detail if detail.get("hole", False) is None else {}), False
    source = saved["hole"]
    if source is None or (
        isinstance(source, dict) and source.get("width") == source.get("height") == 0
    ):
        return {"hole": None}, detail.get("hole") is not None
    if not isinstance(source, dict):
        return {}, False
    width, height = source.get("width"), source.get("height")
    kind = source.get("holeType")
    expected = (
        [kind, width] if kind == "ROUND" and width == height else [kind, width, height]
    )
    if (
        pad["layer"] != 12
        or not _valid_hole(expected)
        or not _pad_drill(detail)
        or detail["plated"] is not saved.get("plated")
        or len(detail["hole"]) != len(expected)
        or detail["hole"][0] != kind
        or any(
            abs(a - b) > 0.0002
            for a, b in zip(detail["hole"][1:], expected[1:], strict=True)
        )
    ):
        return {}, False
    return detail | {"hole": expected}, False


def _corroborated_via(row: dict, observed: dict) -> bool:
    if (
        row.get("viaType") != "NORMAL"
        or "ruleName" not in row
        or row["ruleName"] not in ("", None)
        or observed.get("type") != 0
        or "blind_rule" not in observed
        or observed["blind_rule"] not in ("", None)
        or row.get("netName", "") != observed.get("net", "")
    ):
        return False
    for key, source in (
        ("x", "centerX"),
        ("y", "centerY"),
        ("hole_diameter", "holeDiameter"),
        ("diameter", "viaDiameter"),
    ):
        expected, actual = row.get(source), observed.get(key)
        if not (
            _number(expected) and _number(actual) and abs(expected - actual) <= 0.0002
        ):
            return False
    return observed["diameter"] > observed["hole_diameter"] > 0


class _BoardOpenings(NamedTuple):
    pads: list[dict]
    geometry: dict[str, dict]
    slots: list[Slot]
    vias: dict[str, dict]
    unsupported: list[str]
    unverified_footprints: list[str]
    false_flattened_drills: list[str]


def _board_openings(snapshot: dict) -> _BoardOpenings:
    pads = _rows(snapshot, "pads")
    details = {row["id"]: row for row in _rows(snapshot, "pad_geometry")}
    embedded_section = snapshot["sections"].get("footprint_sources", {})
    sources = (
        embedded_section.get("data", [])
        if embedded_section.get("status") == "read"
        else []
    )
    circles, unsupported, embedded, pad_sources = footprint_openings(
        sources, _rows(snapshot, "components"), pads
    )
    via_section = snapshot["sections"].get("via_geometry", {})
    observed = {}
    for via in via_section.get("data", []):
        item = via["id"]
        observed[item] = {} if item in observed else via
    through = {}
    board_vias = set()
    for kind, item, row in _source(snapshot):
        if kind == "PAD":
            pad_sources[item] = row
        if kind == "FILL" and row.get("layerId") == 12:
            actual, missing = slots(item, row)
            circles.extend(actual)
            unsupported.extend(missing)
        elif kind == "VIA":
            board_vias.add(item)
            reading = observed.get(item, {})
            if _corroborated_via(row, reading):
                through[item] = reading
            else:
                unsupported.append(item)
        elif row.get("layerId") == 47 and kind not in {"LAYER", "LAYER_PHYS"}:
            unsupported.append(item)
    unsupported.extend(sorted(observed.keys() - board_vias))
    flat_only = []
    verified = {}
    for pad in pads:
        item = pad["id"]
        verified[item], corrected = _verified_pad_geometry(
            pad, details.get(item, {}), pad_sources.get(item, {})
        )
        if corrected:
            flat_only.append(item)
    return _BoardOpenings(
        pads, verified, circles, through, unsupported, embedded, flat_only
    )


def _hole_coverage(evidence: _BoardOpenings) -> dict:
    pads, details, openings, through, unsupported, embedded, false_drills = evidence
    gaps = list(unsupported)
    gaps.extend(
        pad["id"]
        for pad in pads
        if "hole" not in details.get(pad["id"], {})
        or (
            details[pad["id"]]["hole"] is not None
            and not _pad_drill(details[pad["id"]])
        )
    )
    complete = not gaps and not embedded
    return {
        "status": "complete" if complete else "partial",
        "message": (
            "Captured pad drills, supported slots and ordinary through vias."
            if complete
            else "Some hole shapes, offsets, spans or embedded footprint slots are unverified."
        ),
        "pads_with_no_drill": sum(
            "hole" in row and row["hole"] is None for row in details.values()
        ),
        "plated_pad_drills": sum(
            _pad_drill(row) and row["plated"] for row in details.values()
        ),
        "non_plated_pad_drills": sum(
            _pad_drill(row) and not row["plated"] for row in details.values()
        ),
        "false_flattened_drill_ids": sorted(false_drills),
        "ordinary_through_vias": len(through),
        "non_plated_slots": len(openings),
        "unsupported_ids": sorted(set(gaps)),
        "embedded_slot_coverage_unverified": embedded,
    }


def hole_coverage(snapshot: dict) -> dict:
    """Distinguish explicit null drills from geometry the desktop did not return."""
    try:
        return _hole_coverage(_board_openings(snapshot))
    except EasyEDAError as error:
        return {"status": "partial", "message": str(error)}


def _mil(value):
    return round(value * 25400)


def _holes(snap):
    return _hole_shapes(_board_openings(snap))


def _hole_shapes(evidence):
    holes = []
    for pad in evidence.pads:
        d = evidence.geometry.get(pad["id"], {})
        if not _pad_drill(d):
            continue
        shape = d["hole"]
        p = aperture(
            pad["x"] * MIL,
            -pad["y"] * MIL,
            shape[-1] * MIL,
            shape[1] * MIL,
            pad["rotation"] + d["hole_rotation"],
            shape[0],
        )
        holes.append(Item(pad["id"], "pad", (p,), plated=d["plated"]))
    for slot in evidence.slots:
        if slot.center is None:
            p = tuple(Pose().point(x, y) for x, y in slot.ring)
        else:
            x, y = slot.center
            p = aperture(
                x * MIL,
                -y * MIL,
                slot.radius * 2 * MIL,
                slot.radius * 2 * MIL,
                0,
                "ROUND",
            )
        holes.append(Item(slot.id, "cutout", (p,), plated=False))
    for key, via in evidence.vias.items():
        holes.append(_via(key, via, "hole_diameter"))
    return holes


def _via(key, via, field):
    d = via[field] * MIL
    p = aperture(via["x"] * MIL, -via["y"] * MIL, d, d, 0, "ROUND")
    return Item(
        key,
        "via" if field == "hole_diameter" else "via_land",
        (p,),
        net=via["net"],
        plated=True,
    )


def _strokes(snapshot, layer, gaps):
    rows = []
    for kind, key, r in _source(snapshot):
        if r.get("layerId") != layer:
            continue
        if kind == "ATTR" and not (r.get("keyVisible") or r.get("valueVisible")):
            continue
        if (
            kind in ("LINE", "POLY", "ARC")
            and _number(r.get("width"))
            and r["width"] > 0
        ):
            try:
                if kind == "POLY":
                    raw = r["path"]
                else:
                    op = ["L"] if kind == "LINE" else ["ARC", r["angle"]]
                    raw = [r["startX"], r["startY"], *op, r["endX"], r["endY"]]
                p = native_path(raw)
                rows.append(
                    Item(
                        key,
                        "route",
                        (p,),
                        r["width"] * MIL,
                        False,
                        r.get("netName", ""),
                    )
                )
                continue
            except (KeyError, ValueError, TypeError, IndexError):
                pass
        if kind in {
            "LINE",
            "POLY",
            "ARC",
            "IMAGE",
            "STRING",
            "FILL",
            "ATTR",
            "POUR",
            "REGION",
            "TEARDROP",
        }:
            gaps[f"unrendered_layer_{layer}_{kind.lower()}"] += 1
    return rows


def _legacy(snapshot, side, gaps, evidence):
    layer = 1 if side == "top" else 2
    key = side.upper()
    silk = "TOP_SILK" if layer == 1 else "BOT_SILK"
    outline = tuple(Vertex(x, -y) for x, y in _rows(snapshot, "outline"))
    origin = _rows(snapshot, "origin")
    pads = {k: r for t, k, r in _source(snapshot) if t == "PAD"}
    placement = _rows(snapshot, "placement")
    instances = {r["id"]: r for r in _rows(snapshot, "components")}
    details = {r["id"]: r for r in _rows(snapshot, "pad_geometry")}
    items = _strokes(snapshot, layer, gaps)
    for row in evidence.pads:
        if row["layer"] not in (12, layer):
            continue
        item = row["id"]
        instance = instances.get(row["component_id"])
        x, y = row["x"] * MIL, -row["y"] * MIL
        p = None
        if instance:
            ref = placement.get("components", {}).get(instance["designator"], {})
            pins = (
                placement.get("footprints", {})
                .get(ref.get("footprint"), {})
                .get("pads", {})
            )
            pin = pins.get(item.removeprefix(instance["id"]), {})
            if pin.get("number") == row["number"] and not details.get(item, {}).get(
                "special"
            ):
                d = pin.get("diameter")
                center = pin.get("location")
                if _number(d) and d > 0:
                    p = aperture(x, y, d, d, 0, "ROUND")
                elif (
                    _plain_ring(pin.get("path"))
                    and isinstance(center, list)
                    and len(center) == 2
                    and all(map(_number, center))
                ):
                    mirror = -1 if instance["side"] == "bottom" else 1
                    pts = [
                        _rotation(
                            mirror * (a - center[0]),
                            b - center[1],
                            instance["rotation"],
                        )
                        for a, b in pin["path"]
                    ]
                    p = tuple(Vertex(x + a, y - b) for a, b in pts)
        else:
            saved = pads.get(item, {})
            spec = saved.get("defaultPad")
            if spec and not saved.get("specialPad") and not spec.get("cornerRadius"):
                try:
                    p = aperture(
                        x,
                        y,
                        spec["width"] * MIL,
                        spec["height"] * MIL,
                        row["rotation"],
                        spec["padType"],
                    )
                except (KeyError, ValueError, TypeError):
                    pass
        if p:
            items.append(
                Item(item, "pad_land", (p,), net=row["net"], pin=row["number"])
            )
        else:
            gaps["unrendered_pad_shapes"] += 1
    items.extend(_via(k, v, "diameter") for k, v in evidence.vias.items())
    return FabView(
        {
            "BOARD_OUTLINE": [Item("profile", "outline", (outline,), 0.1, False)],
            key: items,
            silk: _strokes(snapshot, layer + 2, gaps),
            "DRILLS": _hole_shapes(evidence),
            "SLOTS": [],
        },
        (origin["x"] * MIL, -origin["y"] * MIL),
    )


def _component_poses(snapshot: dict, side: str) -> list[dict]:
    return [
        {
            "id": row["id"],
            "ref": row["designator"],
            "x_nm": _mil(row["x"]),
            "y_nm": _mil(row["y"]),
            "rotation_deg": row["rotation"],
            "side": row["side"],
            "locked": row["locked"],
        }
        for row in _rows(snapshot, "components")
        if row["side"] == side
    ]


def render_snapshot(snapshot: dict, *, side: str, output: str | Path) -> dict:
    """Render captured native records or the corroborated subset of older snapshots."""
    if side not in ("top", "bottom"):
        raise EasyEDAError("INVALID_SIDE", "Select top or bottom.")
    target = snapshot["target"]
    gaps = Counter()
    key = side.upper()
    silk = "TOP_SILK" if side == "top" else "BOT_SILK"
    copper = 1 if side == "top" else 2
    try:
        evidence = _board_openings(snapshot)
        holes_report = _hole_coverage(evidence)
        if holes_report["status"] != "complete":
            gaps["hole_coverage"] += 1
        poses = _component_poses(snapshot, side)
        records = {(kind, item): body for kind, item, body in _source(snapshot)}
        if snapshot["sections"].get("footprint_sources", {}).get(
            "format"
        ) == "native3_records" and any(k == "COMPONENT" for k, _ in records):
            libs = {
                r["footprintUuid"]: _read_footprint(r)
                for r in _rows(snapshot, "footprint_sources")
            }
            view = FabView.from_records(records, libs)
            gaps.update(view.diagnostics)
            if snapshot.get("status") != "complete":
                gaps["partial_snapshot"] += 1
        else:
            view = _legacy(snapshot, side, gaps, evidence)
        pads = sum(p["layer"] in (12, copper) for p in evidence.pads)
        if not pads:
            gaps["side_has_no_captured_pads"] += 1
        svg = write_svg_board(
            view,
            ["BOARD_SUBSTRATE", key, silk, "DRILLS", "SLOTS"],
            mirror=side == "bottom",
            clip_to_outline=False,
            clip_holes_from_copper=False,
        )
    except (EasyEDAError, ValueError, KeyError, TypeError, IndexError) as error:
        return {
            "status": "incomplete",
            "target": target,
            "side": side,
            "missing": {"geometry": str(error)},
        }
    status = "partial" if gaps else "complete"
    message = json.dumps(
        {"coverage": status, "missing": gaps, "holes": holes_report}, ensure_ascii=False
    )
    pose_metadata = escape(json.dumps(poses, ensure_ascii=False, allow_nan=False))
    start = svg.index(">") + 1
    svg = (
        svg[:start]
        + f'\n<desc>{escape(message)}</desc>\n<metadata id="easyeda-component-poses">{pose_metadata}</metadata>'
        + svg[start:]
    )
    holes = view.layers["DRILLS"] + view.layers["SLOTS"]
    via_lands = [i for i in view.layers[key] if i.kind == "via_land"]
    lands = [i for i in view.layers[key] if i.kind == "pad_land"]
    path = Path(output).expanduser().absolute()
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", dir=path.parent, encoding="utf-8", delete=False
        ) as artifact:
            temporary = Path(artifact.name)
            artifact.write(svg)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {
        "status": status,
        "target": target,
        "side": side,
        "path": str(path),
        "items": 1 + len(view.layers[key]) + len(view.layers[silk]) + len(holes),
        "pads": {"rendered": len(lands), "expected": pads},
        "via_lands": len(via_lands),
        "component_poses": poses,
        "holes": holes_report | {"rendered": len(holes)},
        "missing": dict(gaps),
    }
