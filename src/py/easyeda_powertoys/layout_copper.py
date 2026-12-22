"""Preserve planar copper contact when the native router export is unavailable."""

from __future__ import annotations

import json
import math
from itertools import pairwise

from .layout import (
    _MIL_MM,
    _box,
    _collides,
    _cross,
    _error,
    _fail,
    _inside,
    _intersects,
    _moved,
    _native_path,
    _number,
    _point_segment_distance,
    _pose,
    _rotation,
    _rows,
    _section,
)

_MIL_TOLERANCE = 0.2
_REPOUR_COORDINATE_TOLERANCE = 0.000006  # cache units; a half-step at native precision
_REPOUR_ANGLE_TOLERANCE = 1e-8


def source_routing(source: dict, poured: dict, outline: dict) -> dict:
    """Bind native source copper to the editor's independent cached-pour read."""
    if any(
        section["status"] not in ("read", "empty")
        for section in (source, poured, outline)
    ):
        return _error(
            "Source copper, native poured geometry, or the board outline is unavailable."
        )
    raw = [(json.loads(key), row) for key, row in source["data"].items()]
    pour_defs = {item: row for (kind, item), row in raw if kind == "POUR"}
    read_pours = {row["pour"]: row for row in poured["data"]}
    if len(read_pours) != len(poured["data"]) or read_pours.keys() - pour_defs.keys():
        return _error("Ambiguous native pour identities.")
    tracks, vias, fills = [], [], []
    for (kind, item), row in raw:
        layer = row.get("layerId")
        if kind == "VIA":
            coords = [row.get(key) for key in ("centerX", "centerY", "viaDiameter")]
            if (
                row.get("viaType") != "NORMAL"
                or row.get("ruleName")
                or not all(map(_number, coords))
            ):
                return _error(f"Unsupported source via geometry {item}.")
            vias.append(
                {
                    "id": item,
                    "point": coords[:2],
                    "width": coords[2],
                    "net": row.get("netName"),
                }
            )
        elif layer in (1, 2) and kind == "LINE":
            coords = [
                row.get(key) for key in ("startX", "startY", "endX", "endY", "width")
            ]
            if not all(map(_number, coords)) or coords[-1] <= 0:
                return _error(f"Incomplete copper line source {item}.")
            tracks.append(
                {
                    "id": item,
                    "layer": layer,
                    "path": [coords[:2], coords[2:4]],
                    "width": coords[4],
                    "net": row.get("netName"),
                }
            )
        elif layer in (1, 2) and kind not in ("LAYER", "PAD", "COMPONENT", "POUR"):
            return _error(f"Unsupported copper source geometry {kind} {item}.")
        elif kind == "POURED":
            try:
                key, parent = json.loads(item)
                definition, native = pour_defs[parent], read_pours[parent]
                expected = [
                    {"fill": x["fill"], "width": x["strokeWidth"], "source": x["path"]}
                    for x in row["pourFill"]
                ]
                if (
                    key != "POURED"
                    or native["layer"] != definition["layerId"]
                    or native["fills"] != expected
                ):
                    return _error(
                        f"Source pour {item} disagrees with native fill geometry."
                    )
                if any(x["fill"] is not True or x["width"] != 0 for x in expected):
                    return _error(
                        f"Source pour {item} includes unsupported fill strokes."
                    )
            except (KeyError, TypeError, ValueError):
                return _error(f"Missing verifiable cached copper for pour {item}.")
            for entry in expected:
                fills.append(
                    {
                        "id": parent,
                        "layer": native["layer"],
                        "net": definition["netName"],
                        "paths": entry["source"],
                    }
                )
    if set(pour_defs) != {fill["id"] for fill in fills}:
        return _error(
            "At least one source pour has no matching native filled geometry."
        )
    if fills and not _corroborate_decimil(fills, outline["data"]):
        return _error(
            "Cached pour coordinate scale could not be verified against the native board span."
        )
    return _section({"tracks": tracks, "vias": vias, "pours": fills}) | {
        "origin": "native_pcb_source"
    }


def _corroborate_decimil(fills: list, outline: list) -> bool:
    # This older cache encodes sampled paths at one coordinate per ten mil.
    # Require two opposing edges of a full-board pour to corroborate the scale.
    left, _, right, _ = _box(outline)
    for entry in fills:
        bounds = [_box(path) for raw in entry["paths"] if (path := _native_path(raw))]
        if not bounds:
            return False
        factors = [
            scale
            for scale in (1, 10)
            if all(
                abs(actual - expected) <= (right - left) * 0.02
                for actual, expected in (
                    (min(b[0] for b in bounds) * scale * _MIL_MM, left),
                    (max(b[2] for b in bounds) * scale * _MIL_MM, right),
                )
            )
        ]
        if factors != [10]:
            return False
    return True


def _pad_outline(pad: dict, info: dict, move: dict) -> tuple[list, list]:
    shape = info.get("path")
    center = info.get("location")
    if (
        info.get("number") != pad["number"]
        or pad["layer"] not in info.get("layers", [])
        or not isinstance(center, list)
        or len(center) != 2
        or not all(map(_number, center))
    ):
        _fail("INCOMPLETE_LAYOUT", f"No corroborating land geometry for {pad['id']}.")
    if not shape and _number(info.get("diameter")) and info["diameter"] > 0:
        # An outer polygon encloses the exact circle conservatively.
        radius = info["diameter"] / (2 * math.cos(math.pi / 32))
        points = [
            (radius * math.cos(i * math.tau / 32), radius * math.sin(i * math.tau / 32))
            for i in range(32)
        ]
        points.append(points[0])
    elif (
        isinstance(shape, list)
        and len(shape) >= 4
        and shape[0] == shape[-1]
        and all(
            isinstance(p, list) and len(p) == 2 and all(map(_number, p)) for p in shape
        )
    ):
        points = [(p[0] - center[0], p[1] - center[1]) for p in shape]
    else:
        _fail("INCOMPLETE_LAYOUT", f"Unsupported land geometry for {pad['id']}.")
    old = move["expected"]
    mirror = -1 if old["side"] == "bottom" else 1
    # Cross-check the footprint-local land position with the native pad center.
    cx, cy = _rotation(
        mirror * center[0] / _MIL_MM, center[1] / _MIL_MM, old["rotation"]
    )
    if math.dist((old["x"] + cx, old["y"] + cy), (pad["x"], pad["y"])) > _MIL_TOLERANCE:
        _fail(
            "INCOMPLETE_LAYOUT",
            f"Footprint land and native pad disagree for {pad['id']}.",
        )
    rotated = [
        _rotation(mirror * x / _MIL_MM, y / _MIL_MM, old["rotation"]) for x, y in points
    ]
    before = [(x + pad["x"], y + pad["y"]) for x, y in rotated]
    after = [_moved(point, old, move["pose"]) for point in before]
    return before, after


def _clearance(rules: dict, layer: int, copper: str) -> float:
    try:
        table = rules["configuration"]["config"]["Spacing"]["Safe Spacing"]
        values = []
        for rule in table.values():
            active = rule["tables"].get(str(layer))
            if active is None or active["status"] != 1:
                continue
            if rule["unit"] != "mil":
                raise ValueError
            row = rule["row"].index(copper)
            column = rule["column"].index("SMD Pad")
            row, column = max(row, column), min(row, column)
            number = active["content"][row][column]
            if not _number(number) or number < 0:
                raise ValueError
            values.append(number)
        if values:
            return max(values)
    except (TypeError, ValueError, KeyError, IndexError):
        pass
    _fail(
        "INCOMPLETE_LAYOUT",
        f"No mil-based SMD pad to {copper} spacing rule for layer {layer}.",
    )


def _point_to_ring(point: tuple, ring: list) -> float:
    return min(_point_segment_distance(point, a, b) for a, b in pairwise(ring))


def _segments_distance(a: tuple, b: tuple, c: tuple, d: tuple) -> float:
    if _intersects(a, b, c, d):
        return 0
    return min(
        _point_segment_distance(p, u, v)
        for p, u, v in ((a, c, d), (b, c, d), (c, a, b), (d, a, b))
    )


def _ring_distance(first: list, second: list, margin: float) -> float:
    first_box = _box(first)
    closest = math.inf
    for a, b in pairwise(second):
        if _collides(first_box, _box([a, b]), margin + _MIL_TOLERANCE):
            closest = min(
                closest, *(_segments_distance(a, b, c, d) for c, d in pairwise(first))
            )
    return closest


def _rings(fills: list) -> list:
    result = []
    for entry in fills:
        rings = []
        for raw in entry["paths"]:
            native = _native_path(raw)
            if not native or math.dist(native[0], native[-1]) > 0.001:
                _fail(
                    "INCOMPLETE_LAYOUT",
                    f"Unsupported contour in cached pour {entry['id']}.",
                )
            ring = [(x * 10, y * 10) for x, y in native]
            ring[-1] = ring[0]
            area = sum(_cross((0, 0), a, b) for a, b in pairwise(ring))
            if len(ring) < 4 or abs(area) < 1e-6:
                _fail(
                    "INCOMPLETE_LAYOUT",
                    f"Degenerate contour in cached pour {entry['id']}.",
                )
            rings.append((ring, _box(ring), int(math.copysign(1, area))))
        result.append((entry, rings))
    return result


def _pour_contact(
    ring: list, rings: list, clearance: float
) -> tuple[str, tuple[int, ...], float]:
    x, y = (
        sum(point[axis] for point in ring[:-1]) / (len(ring) - 1) for axis in (0, 1)
    )
    winding, distance = 0, math.inf
    enclosed = []
    for index, (path, bbox, sign) in enumerate(rings):
        if (
            bbox[0] <= x <= bbox[2]
            and bbox[1] <= y <= bbox[3]
            and _inside((x, y), path)
        ):
            winding += sign
            enclosed.append(index)
        if _collides(_box(ring), bbox, clearance + _MIL_TOLERANCE):
            if _inside(path[0], ring):
                return "boundary", (), 0
            distance = min(distance, _ring_distance(ring, path, clearance))
    if distance <= _MIL_TOLERANCE:
        return "boundary", (), distance
    if winding:
        return "connected", tuple(enclosed), distance
    if distance <= clearance + _MIL_TOLERANCE:
        return "near", (), distance
    return "clear", (), distance


def _local_land(placement: dict, component: dict, pad: dict) -> dict:
    name = placement["components"][component["designator"]]["footprint"]
    return placement["footprints"][name]["pads"].get(
        pad["id"].removeprefix(component["id"]), {}
    )


def _translated_ring(ring: list, dx: float, dy: float) -> list:
    return [(x + dx, y + dy) for x, y in ring]


def _apertures(snapshot: dict, moves: list, signals: set[str], pours: list) -> dict:
    placement = _rows(snapshot, "placement")
    pads = _rows(snapshot, "pads")
    moved = {move["id"]: move for move in moves}
    amendments = {}
    for pad in pads:
        if pad["id"] not in signals or pad["component_id"] not in moved:
            continue
        move = moved[pad["component_id"]]
        old, new = move["expected"], move["pose"]
        if abs((new["rotation"] - old["rotation"] + 180) % 360 - 180) > 0.0002:
            _fail(
                "PLACEMENT_CONFLICT",
                "A checked pour aperture supports translation only.",
            )
        dx, dy = new["x"] - old["x"], new["y"] - old["y"]
        before, _ = _pad_outline(pad, _local_land(placement, move, pad), move)
        options = []
        for entry, rings in pours:
            if entry["layer"] != pad["layer"] or pad["net"] == entry["net"]:
                continue
            old_state, _, _ = _pour_contact(before, rings, 0)
            if old_state != "clear":
                continue
            enclosing = [
                (index, sign, _box(path))
                for index, (path, _, sign) in enumerate(rings)
                if all(_inside(point, path) for point in before[:-1])
                and _ring_distance(before, path, 0) > _MIL_TOLERANCE
            ]
            # Exactly one exterior and its immediate clearance aperture.
            if len(enclosing) == 2 and enclosing[0][1] != enclosing[1][1]:
                inside = min(
                    enclosing,
                    key=lambda entry: (
                        (entry[2][2] - entry[2][0]) * (entry[2][3] - entry[2][1])
                    ),
                )
                options.append((entry["id"], inside[0]))
        if len(options) != 1 or options[0] in amendments:
            _fail(
                "INCOMPLETE_LAYOUT",
                f"Cannot assign one existing pour aperture to pad {pad['id']}.",
            )
        amendments[options[0]] = (dx, dy, pad["id"])
    if not amendments:
        _fail(
            "INCOMPLETE_LAYOUT",
            "No explicitly moved signal pad has a verified copper aperture to rebuild.",
        )
    return amendments


def _repour_environment(
    snapshot: dict, moves: list, pours: list, amendments: dict
) -> list:
    routing = _rows(snapshot, "routing")
    placement = _rows(snapshot, "placement")
    pads = _rows(snapshot, "pads")
    by_id = {row["id"]: row for row in _rows(snapshot, "components")}
    moved_ids = {move["id"] for move in moves}
    updated = []
    for entry, rings in pours:
        revised = []
        for index, (ring, bbox, sign) in enumerate(rings):
            change = amendments.get((entry["id"], index))
            if change:
                new = _translated_ring(ring, *change[:2])
                revised.append((new, _box(new), sign))
            else:
                revised.append((ring, bbox, sign))
        for index, (new, bbox, _) in enumerate(revised):
            if (entry["id"], index) not in amendments:
                continue
            others = revised[:index] + revised[index + 1 :]
            state, _, _ = _pour_contact(new, others, 0)
            if state != "connected":
                _fail(
                    "PLACEMENT_CONFLICT",
                    f"Translated aperture in {entry['id']} crosses existing copper boundaries.",
                )
            old = rings[index][0]
            layer = entry["layer"]
            for track in routing["tracks"]:
                if track["layer"] != layer:
                    continue
                if any(_inside(point, new) for point in track["path"]) or (
                    _ring_distance(new, track["path"], track["width"] / 2)
                    <= track["width"] / 2 + _MIL_TOLERANCE
                ):
                    _fail(
                        "PLACEMENT_CONFLICT",
                        f"Translated aperture in {entry['id']} reaches trace {track['id']}.",
                    )
            for via in routing["vias"]:
                if (
                    _inside(via["point"], new)
                    or _point_to_ring(via["point"], new)
                    <= via["width"] / 2 + _MIL_TOLERANCE
                ):
                    _fail(
                        "PLACEMENT_CONFLICT",
                        f"Translated aperture in {entry['id']} reaches via {via['id']}.",
                    )
            for pad in pads:
                if pad["component_id"] in moved_ids or pad["layer"] not in (layer, 12):
                    continue
                component = by_id.get(pad["component_id"])
                info = (
                    _local_land(placement, component, pad)
                    if component is not None
                    else {}
                )
                # Use captured local pad extents to avoid loading unrelated land shapes.
                local = info.get("path")
                diameter = info.get("diameter")
                center = info.get("location")
                radius = math.inf
                if local and center:
                    radius = max(math.dist(center, p) for p in local) / _MIL_MM
                elif _number(diameter):
                    radius = diameter / (2 * _MIL_MM)
                x, y = pad["x"], pad["y"]
                if not any(
                    _collides(
                        _box(shape),
                        (x - radius, y - radius, x + radius, y + radius),
                        _MIL_TOLERANCE,
                    )
                    for shape in (old, new)
                ):
                    continue
                if component is None:
                    _fail(
                        "INCOMPLETE_LAYOUT",
                        f"No verified local shape for neighboring pad {pad['id']}.",
                    )
                pose = _pose(component)
                boundary, _ = _pad_outline(
                    pad | {"layer": layer}, info, {"expected": pose, "pose": pose}
                )
                if any(
                    _inside((x, y), shape)
                    or _inside(shape[0], boundary)
                    or _ring_distance(boundary, shape, 0) <= _MIL_TOLERANCE
                    for shape in (old, new)
                ):
                    _fail(
                        "PLACEMENT_CONFLICT",
                        f"Translated aperture in {entry['id']} would change fixed pad {pad['id']} contact.",
                    )
        updated.append((entry, rings, revised))
    return updated


def check_source_copper(
    snapshot: dict, moves: list, repour_signals: set[str] | None = None
) -> None:
    """Check the moved SMD lands without rebuilding copper or changing nets."""
    routing = _rows(snapshot, "routing")
    placement = _rows(snapshot, "placement")
    rules = _rows(snapshot, "rules")
    moves_by_id = {move["id"]: move for move in moves}
    pours = _rings(routing["pours"])
    repour = repour_signals is not None
    amendments = _apertures(snapshot, moves, repour_signals, pours) if repour else {}
    revised = (
        _repour_environment(snapshot, moves, pours, amendments)
        if repour
        else [(entry, rings, rings) for entry, rings in pours]
    )
    signal_apertures = {
        (pour, pad): index for (pour, index), (_, _, pad) in amendments.items()
    }
    for pad in _rows(snapshot, "pads"):
        if not (move := moves_by_id.get(pad["component_id"])):
            continue
        layer = pad["layer"]
        if layer not in (1, 2):
            _fail(
                "INCOMPLETE_LAYOUT",
                f"Source copper checks support only moved outer-layer SMD pads: {pad['id']}.",
            )
        info = _local_land(placement, move, pad)
        before, after = _pad_outline(pad, info, move)
        for track in routing["tracks"]:
            if track["layer"] == layer:
                margin = _clearance(rules, layer, "Track") + track["width"] / 2
                if any(
                    any(_inside(point, path) for point in track["path"])
                    or _ring_distance(path, track["path"], margin)
                    <= margin + _MIL_TOLERANCE
                    for path in (before, after)
                ):
                    _fail(
                        "PLACEMENT_CONFLICT",
                        f"Move could change trace {track['id']} contact for {pad['id']}.",
                    )
        for via in routing["vias"]:
            margin = _clearance(rules, layer, "Via") + via["width"] / 2
            if any(
                _inside(via["point"], path)
                or _point_to_ring(via["point"], path) <= margin + _MIL_TOLERANCE
                for path in (before, after)
            ):
                _fail(
                    "PLACEMENT_CONFLICT",
                    f"Move could change via {via['id']} contact for {pad['id']}.",
                )
        for entry, rings, new_rings in revised:
            if entry["layer"] != layer:
                continue
            rule = _clearance(rules, layer, "Copper/Plane Zone")
            # 4.1.126 measured 4.1 mil at an 8.025 mil cached contour gap
            # on 1101, with the marker at the midpoint. Keep the entire
            # separation conservative on this cached geometry path.
            margin = 2 * rule
            old, old_rings, _ = _pour_contact(before, rings, margin)
            new, connected_rings, distance = _pour_contact(after, new_rings, margin)
            aperture = signal_apertures.get((entry["id"], pad["id"]))
            if aperture is not None and old == new == "near":
                # Rebuilding must retain this pad's old aperture dimensions
                # and pad-relative pose. The reopened geometry and DRC gate
                # still verify the native result independently.
                continue
            if (
                old == "connected" == new
                and old_rings == connected_rings
                and pad["net"] == entry["net"]
            ):
                continue
            if old in {"boundary", "connected"} or new != "clear":
                _fail(
                    "PLACEMENT_CONFLICT",
                    f"Move could change pour {entry['id']} contact or clearance for {pad['id']}. "
                    f"Cached boundary gap {distance:.3f} mil, "
                    f"conservative requirement {margin + _MIL_TOLERANCE:.3f} mil "
                    f"for the {rule:.3f} mil native rule.",
                )


def _shifted_tokens(raw: list, dx: float, dy: float) -> tuple[list, list]:
    translated = []
    angle_fields = []
    position = 0
    half = 0
    while position < len(raw):
        value = raw[position]
        if value == "L":
            translated.append(value)
            position += 1
        elif value == "ARC":
            translated.extend(raw[position : position + 2])
            angle_fields.append(position + 1)
            position += 2
        else:
            if not _number(value):
                raise ValueError("Unsupported native contour token.")
            translated.append(value + (dx if half == 0 else dy) / 10)
            half ^= 1
            position += 1
    if half:
        raise ValueError("Incomplete native contour coordinate.")
    return translated, angle_fields


def _same_contour(expect: list, actual: list, angle_fields: list) -> bool:
    if len(expect) != len(actual):
        return False
    limits = set(angle_fields)
    return all(
        (left == right)
        if isinstance(left, str)
        else (
            _number(right)
            and abs(left - right)
            <= (
                _REPOUR_ANGLE_TOLERANCE
                if index in limits
                else _REPOUR_COORDINATE_TOLERANCE
            )
        )
        for index, (left, right) in enumerate(zip(expect, actual))
    )


def _matches_contours(before: list, after: list, shifts: dict) -> bool:
    if len(before) != len(after):
        return False
    available = set(range(len(after)))
    for index, raw in enumerate(before):
        dx, dy = shifts.get(index, (0, 0))
        expect, angle_fields = _shifted_tokens(raw, dx, dy)
        possible = []
        for candidate in available:
            path = after[candidate]
            if len(expect) != len(path) or any(
                abs(expect[i] - path[i]) > _REPOUR_COORDINATE_TOLERANCE for i in (0, 1)
            ):
                continue
            if _same_contour(expect, path, angle_fields):
                possible.append(candidate)
        if len(possible) != 1:
            return False
        available.remove(possible[0])
    return True


def verify_repoured_source(
    before: dict, after: dict, moves: list, signals: set[str]
) -> tuple[set[str], dict]:
    """Admit only a bijection of protected and specifically translated point/arc contours."""
    original = _rows(before, "routing")
    updated = _rows(after, "routing")
    if not isinstance(original.get("pours"), list) or not isinstance(
        updated.get("pours"), list
    ):
        return set(), {
            "status": "failed",
            "message": "Missing corroborated native pour geometry after save.",
        }
    expected_moves = _apertures(before, moves, signals, _rings(original["pours"]))
    accepted, problems, verified = set(), [], []
    old_records, new_records = (
        _rows(snapshot, "source_records") for snapshot in (before, after)
    )
    for pour in sorted({key[0] for key in expected_moves}):
        source = json.dumps(
            ("POURED", json.dumps(("POURED", pour), separators=(",", ":"))),
            separators=(",", ":"),
        )
        try:
            old, new = old_records[source], new_records[source]
            if {k: v for k, v in old.items() if k != "pourFill"} != {
                k: v for k, v in new.items() if k != "pourFill"
            }:
                raise ValueError("Changed pour metadata.")
            (old_fill,) = old["pourFill"]
            (new_fill,) = new["pourFill"]
            old_meta, new_meta = (
                {k: v for k, v in row.items() if k not in ("id", "path")}
                for row in (old_fill, new_fill)
            )
            if old_meta != new_meta:
                raise ValueError("Changed native fill style or stroke width.")
            shifts = {
                i: (dx, dy)
                for (owner, i), (dx, dy, _) in expected_moves.items()
                if owner == pour
            }
            if not _matches_contours(old_fill["path"], new_fill["path"], shifts):
                raise ValueError(
                    "Expected a unique match for every fixed or translated native contour."
                )
        except (KeyError, TypeError, ValueError) as error:
            problems.append({"pour": pour, "message": str(error)})
            continue
        accepted.add(source)
        verified.append(
            {
                "pour": pour,
                "fixed_contours": len(old_fill["path"]) - len(shifts),
                "translated": [
                    {"pad": pad, "contour": i, "dx_mil": dx, "dy_mil": dy}
                    for (owner, i), (dx, dy, pad) in expected_moves.items()
                    if owner == pour
                ],
            }
        )
    return accepted, {
        "status": "failed" if problems else "verified",
        "verified": verified,
        "problems": problems,
    }
