"""Read and verify bounded PCB component placement on a local project copy."""

from __future__ import annotations

import hashlib
import json
import math
import tempfile
from collections import Counter
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path
from typing import Any

from ._desktop import EasyEDAError

_MIL_MM = 0.0254
_POSE_EPS = 0.0002
_PAD_EPS = 0.15  # The flattened pad API reports centers on a 0.1 mil grid.
_STABLE = ("outline", "routing", "source_records", "pad_geometry", "drc")
_OUTLINE_JOIN_MIL = 0.05
_ARC_SAGITTA_MIL = 0.01
_VOLATILE = {"DOCHEAD", "ACTIVE_LAYER", "PRIMITIVE", "PREFERENCE"}
_SIDE = {"top": 1, "bottom": 2}


def _digest(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode()).hexdigest()


def _fail(code: str, message: str) -> None:
    raise EasyEDAError(code, message)


def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _rows(snapshot: dict, name: str) -> Any:
    section = snapshot["sections"][name]
    if section["status"] not in {"read", "empty"}:
        _fail("INCOMPLETE_LAYOUT", f"{name}: {section.get('message', 'no data')}")
    return section["data"]


def _section(data: Any) -> dict:
    return {"status": "read" if data else "empty", "data": data}


def _error(message: str) -> dict:
    return {"status": "error", "message": message}


def _parse_source(section: dict, pcb: str) -> dict:
    if section["status"] != "read":
        return section
    records = {}
    headers = 0
    try:
        for line in section["data"].replace("\r\n", "\n").split("|\n"):
            if not line:
                continue
            header_text, body_text = line.rstrip("|").split("||", 1)
            header, body = json.loads(header_text), json.loads(body_text)
            kind = header["type"]
            if kind == "DOCHEAD":
                headers += 1
                if body["docType"] != "PCB" or body["uuid"] != pcb:
                    return _error(
                        "The native source header identifies a different PCB."
                    )
            if kind in _VOLATILE:
                continue
            key = json.dumps((kind, header["id"]), separators=(",", ":"))
            if key in records:
                return _error(f"Duplicate PCB source record {key}.")
            records[key] = body
    except (AttributeError, ValueError, KeyError, TypeError) as error:
        return _error(f"Cannot parse native PCB source records. {error}")
    if headers != 1 or not records:
        return _error("Expected one PCB source header and its document records.")
    return _section(records)


def _normalize_drc(section: dict) -> dict:
    if section["status"] != "read":
        return section
    drc = section["data"]
    if (
        not isinstance(drc, dict)
        or drc.get("failedItems") != 0
        or drc.get("state") not in ("passed", "failed")
        or not isinstance(drc.get("violations"), list)
        or drc.get("totalCount") != len(drc["violations"])
        or any(not isinstance(item, dict) for item in drc["violations"])
    ):
        return _error("DRC check returned an incomplete violation list.")
    rows = [
        {key: value for key, value in row.items() if key != "globalIndex"}
        for row in drc["violations"]
    ]
    return _section(sorted(rows, key=_digest))


def _plain_ring(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) >= 4
        and value[0] == value[-1]
        and all(
            isinstance(p, list) and len(p) == 2 and all(map(_number, p)) for p in value
        )
        and abs(sum(a[0] * b[1] - a[1] * b[0] for a, b in pairwise(value))) > 1e-9
    )


def _straight_path(path: Any) -> list[tuple[float, float]]:
    """Decode an open native POLY in mil, preserving only explicit segments."""
    if not isinstance(path, list):
        return []
    if len(path) == 7 and path[0] == "R":
        _, x, y, width, height, angle, radius = path
        if not all(map(_number, path[1:])) or min(width, height) <= 0 or radius:
            return []
        dx, dy = _rotation(width, 0, angle)
        hx, hy = _rotation(0, -height, angle)
        return [
            (x, y),
            (x + dx, y + dy),
            (x + dx + hx, y + dy + hy),
            (x + hx, y + hy),
            (x, y),
        ]
    if len(path) < 5 or path[2] != "L" or not all(map(_number, path[:2])):
        return []
    points = [(path[0], path[1])]
    offset = 2
    while offset < len(path):
        if path[offset] == "L":
            offset += 1
        pair = path[offset : offset + 2]
        if len(pair) != 2 or not all(map(_number, pair)):
            return []
        points.append((pair[0], pair[1]))
        offset += 2
    return points


def _routing_arcs_match(path, placement):
    if not (
        isinstance(path, list)
        and len(path) >= 3
        and all(
            isinstance(p, list) and len(p) in (2, 3) and all(map(_number, p))
            for p in path
        )
        and len(path[0]) == 2
        and path[-1][:2] == path[0]
        and any(len(p) == 3 for p in path)
        and _plain_ring(placement)
    ):
        return False
    # Pro rounds placement vertices to six decimals in mm.
    tolerance = 1e-6
    index = 0
    for a, b in pairwise(path):
        if math.dist(placement[index], a[:2]) > tolerance or a[:2] == b[:2]:
            return False
        end = index + 1
        if len(b) == 3:
            sweep = b[2]
            if not 1e-6 < abs(sweep) < 360 - 1e-6:
                return False
            while end < len(placement) and math.dist(placement[end], b[:2]) > tolerance:
                end += 1
            if end >= len(placement) or end == index + 1:
                return False
            offset = 0.5 / math.tan(math.radians(sweep) / 2)
            x = (a[0] + b[0]) / 2 - (b[1] - a[1]) * offset
            y = (a[1] + b[1]) / 2 + (b[0] - a[0]) * offset
            for j in range(index + 1, end):
                angle = sweep * (j - index) / (end - index)
                dx, dy = _rotation(a[0] - x, a[1] - y, angle)
                if not math.dist((x + dx, y + dy), placement[j]) <= tolerance:
                    return False
        if end >= len(placement) or math.dist(placement[end], b[:2]) > tolerance:
            return False
        index = end
    return index == len(placement) - 1


def _outline(route: dict, source: dict, placement: dict | None = None) -> dict:
    if route["status"] != "read":
        return _native_outline(source, placement) if placement is not None else route
    if source["status"] != "read":
        return _error("Missing PCB source for the board outline.")
    outline = route["data"].get("boardOutline")
    path = outline.get("path") if isinstance(outline, dict) else None
    if not _plain_ring(path):
        if (
            placement
            and placement["status"] == "read"
            and _routing_arcs_match(
                path, placement["data"].get("boardOutline", {}).get("path")
            )
        ):
            return _native_outline(source, placement)
        return _error(
            "Expected a closed board outline corroborated by the routing export."
        )
    edges = list(pairwise(path))
    # Only a single simple boundary is supported by placement clearance checks.
    for i, (a, b) in enumerate(edges):
        if a == b or any(
            _intersects(a, b, *edges[j])
            for j in range(i + 2, len(edges))
            if not (i == 0 and j == len(edges) - 1)
        ):
            return _error(
                "The exported board outline crosses itself or contains a collapsed edge."
            )

    native = []
    for key, body in source["data"].items():
        kind = json.loads(key)[0]
        if body.get("layerId") != 11 or kind in {"LAYER", "LAYER_PHYS"}:
            continue
        if kind == "LINE":
            coords = [body.get(key) for key in ("startX", "startY", "endX", "endY")]
            points = (
                [tuple(coords[:2]), tuple(coords[2:])]
                if all(map(_number, coords))
                else []
            )
        elif kind == "POLY":
            points = _straight_path(body.get("path"))
        else:
            points = []
        if not points:
            return _error(f"Unsupported {kind} geometry on the board outline layer.")
        native.extend(pairwise(points))
    if len(native) != len(edges):
        return _error(
            "The native source and routing export have different board outline edge counts."
        )

    def matches(scale: float) -> bool:
        # The routing export uses 39.37 mil/mm in the qualified desktop release.
        # Roundoff of a four-decimal mm export is under 0.002 mil.
        vertices = [(x * scale, y * scale) for x, y in path[:-1]]
        observed = []
        for segment in native:
            ends = []
            for x, y in segment:
                hits = [
                    i
                    for i, (vx, vy) in enumerate(vertices)
                    if abs(x - vx) <= 0.003 and abs(y - vy) <= 0.003
                ]
                if len(hits) != 1:
                    return False
                ends.append(hits[0])
            observed.append(tuple(sorted(ends)))
        expected = [
            tuple(sorted((i, (i + 1) % len(vertices)))) for i in range(len(vertices))
        ]
        return sorted(observed) == sorted(expected)

    if not any(matches(scale) for scale in (1 / _MIL_MM, 39.37)):
        return _error(
            "The native board outline endpoints disagree with the routing export."
        )
    return _section(path)


def _native_path(path: Any) -> list[tuple[float, float]]:
    """Decode a native open line/circular arc path with bounded chord error."""
    if points := _straight_path(path):
        return points
    if not isinstance(path, list) or len(path) < 6 or not all(map(_number, path[:2])):
        return []
    points = [(path[0], path[1])]
    i = 2
    while i < len(path):
        if path[i] == "L":
            i += 1
            while i + 1 < len(path) and all(map(_number, path[i : i + 2])):
                points.append((path[i], path[i + 1]))
                i += 2
        elif path[i] == "ARC":
            values = path[i + 1 : i + 4]
            if len(values) != 3 or not all(map(_number, values)):
                return []
            rotation, x, y = values
            start_x, start_y = points[-1]
            dx, dy = x - start_x, y - start_y
            if not 1e-6 < abs(rotation) < 360 - 1e-6 or (dx, dy) == (0, 0):
                return []
            sweep = math.radians(rotation)
            offset = 0.5 / math.tan(sweep / 2)
            center = ((start_x + x) / 2 - dy * offset, (start_y + y) / 2 + dx * offset)
            radius = math.dist(center, (x, y))
            step = min(
                math.pi / 4, 2 * math.acos(max(-1, 1 - _ARC_SAGITTA_MIL / radius))
            )
            if not step or abs(sweep) / step > 4096:
                return []
            count = math.ceil(abs(sweep) / step)
            for j in range(1, count):
                ax, ay = _rotation(
                    start_x - center[0], start_y - center[1], rotation * j / count
                )
                points.append((center[0] + ax, center[1] + ay))
            points.append((x, y))
            i += 4
        else:
            return []
    return points


def _source_outline_pieces(source: dict) -> list:
    pieces = []
    for key, row in source.items():
        kind = json.loads(key)[0]
        if row.get("layerId") != 11 or kind in {"LAYER", "LAYER_PHYS"}:
            continue
        if kind == "LINE":
            coords = [row.get(field) for field in ("startX", "startY", "endX", "endY")]
            path = (
                [tuple(coords[:2]), tuple(coords[2:])]
                if all(map(_number, coords))
                else []
            )
        else:
            path = _native_path(row.get("path")) if kind == "POLY" else []
        if len(path) < 2:
            return []
        pieces.append(path)
    return pieces


def _point_segment_distance(point: tuple, a: tuple, b: tuple) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    if not length:
        return math.dist(point, a)
    t = max(0, min(1, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length))
    return math.dist(point, (a[0] + t * dx, a[1] + t * dy))


def _native_outline(source: dict, placement: dict) -> dict:
    if source["status"] != "read" or placement["status"] != "read":
        return _error("Missing PCB source or native placement outline.")
    pieces = _source_outline_pieces(source["data"])
    candidate = placement["data"].get("boardOutline", {}).get("path")
    if not pieces or not _plain_ring(candidate):
        return _error(
            "Native PCB source and placement export did not expose a closed outline."
        )
    ring = list(pieces.pop(0))
    while pieces:
        matches = [
            (index, reverse)
            for index, piece in enumerate(pieces)
            for reverse, point in ((False, piece[0]), (True, piece[-1]))
            if math.dist(ring[-1], point) <= _OUTLINE_JOIN_MIL
        ]
        if len(matches) != 1:
            return _error("Native PCB outline has open or ambiguous segment endpoints.")
        index, reverse = matches[0]
        piece = pieces.pop(index)
        if reverse:
            piece = piece[::-1]
        ring.extend(piece[1:])
    if math.dist(ring[0], ring[-1]) > _OUTLINE_JOIN_MIL:
        return _error("Native PCB outline is open.")
    ring[-1] = ring[0]
    mm_ring = [[x * _MIL_MM, y * _MIL_MM] for x, y in ring]
    if not _plain_ring(mm_ring):
        return _error("Native PCB outline has no board area.")
    edges = list(pairwise(mm_ring))
    for i, (a, b) in enumerate(edges):
        if a == b or any(
            _intersects(a, b, *edges[j])
            for j in range(i + 2, len(edges))
            if not (i == 0 and j == len(edges) - 1)
        ):
            return _error("Native PCB outline has intersecting or collapsed edges.")
    # The layout export is a placement envelope inset from the centerline.
    # It must be inside the actual profile and agree with the complete boundary.
    checks = [(point, edges) for point in candidate[:-1]] + [
        (point, list(pairwise(candidate))) for point in mm_ring[:-1]
    ]
    if any(not _inside(point, mm_ring) for point in candidate[:-1]) or any(
        min(_point_segment_distance(point, a, b) for a, b in other) > 0.35
        for point, other in checks
    ):
        return _error("Native PCB outline and placement envelope disagree.")
    return _section(mm_ring) | {
        "origin": "native_source_corroborated_by_placement",
        "tolerance_mm": (_OUTLINE_JOIN_MIL + _ARC_SAGITTA_MIL) * _MIL_MM,
    }


def _layout_digest(snapshot: dict) -> str:
    sections = snapshot["sections"] | {"components": _component_content(snapshot)}
    footprints = sections.get("footprint_sources", {})
    if footprints.get("format") == "native3_records":
        from .footprint_holes import footprint_content

        sections["footprint_sources"] = footprint_content(footprints)
    return _digest(
        {
            "layout_schema_version": snapshot["layout_schema_version"],
            "coordinates": snapshot["coordinates"],
            "sections": sections,
        }
    )


def _component_content(snapshot: dict) -> dict:
    section = snapshot["sections"]["components"]
    if section["status"] not in ("read", "empty"):
        return section
    project = snapshot["target"]["project"]
    rows = []
    for row in section["data"]:
        footprint = row["footprint"]
        if footprint and footprint.get("libraryUuid") == project:
            row = row | {"footprint": footprint | {"libraryUuid": "project-local"}}
        rows.append(row)
    return section | {"data": rows}


def layout_snapshot(
    client,
    session: str,
    *,
    project: str,
    board: str,
    pcb: str,
    task: dict | None = None,
) -> dict:
    """Capture pad nets, PCB source, layout geometry, and native DRC in two invocations."""
    target = {"project": project, "board": board, "pcb": pcb}
    snapshot = client.snapshot(session, **target)
    value = client._invoke(session, "layout.js", {"operation": "snapshot", **target})
    try:
        extra = json.loads(value["payload"])
    except (KeyError, TypeError, ValueError) as error:
        raise EasyEDAError(
            "INVALID_RESPONSE", "The layout payload was not valid JSON."
        ) from error
    source = _parse_source(extra["source"], pcb)
    sessions = client._sessions()
    path = sessions.get(session, {}).get("path")
    footprints = extra["footprints"]
    if footprints["status"] != "read" and extra["source"]["status"] == "read":
        from .footprint_holes import saved_footprints

        versions = saved_footprints(path, extra["source"]["data"], pcb)
        if versions:
            footprints = _section(versions) | {"origin": "matching_saved_pcb"}
    if footprints["status"] == "read":
        footprints = footprints | {"format": "native3_records"}
    outline = _outline(extra["routing"], source, extra["placement"])
    routing = extra["routing"]
    if routing["status"] != "read" and "poured" in extra:
        from .layout_copper import source_routing

        fallback = source_routing(source, extra["poured"], outline)
        routing = fallback | {"export_message": routing.get("message")}
    sections = snapshot["sections"] | {
        "source_records": source,
        "outline": outline,
        "placement": extra["placement"],
        "routing": routing,
        "pad_geometry": extra["pad_geometry"],
        "via_geometry": extra.get(
            "via_geometry", _error("Native via geometry was not collected.")
        ),
        "footprint_sources": footprints,
        "drc": _normalize_drc(extra["drc"]),
    }
    result = snapshot | {
        "layout_schema_version": 1,
        "source": snapshot["source"] | {"path": path},
        "sections": sections,
    }
    complete = all(
        sections[key]["status"] in ("read", "empty")
        for key in (*_STABLE, "components", "pads", "rules", "origin", "placement")
    )
    result["status"] = "complete" if complete else "partial"
    result["digest"] = _layout_digest(result) if complete else None
    if task is not None:
        result["task_digest"] = _digest(task)
        if complete:
            parsed = _task(task, result)
            result["measurements"] = _measure(result, parsed["pad_pairs"])
    return result


def _validate_baseline(baseline: dict, task: dict) -> None:
    if (
        baseline.get("layout_schema_version") != 1
        or baseline.get("status") != "complete"
    ):
        _fail(
            "INCOMPLETE_LAYOUT",
            "Capture a complete layout snapshot before planning a move.",
        )
    if baseline.get("digest") != _layout_digest(baseline):
        _fail("BASELINE_CONFLICT", "The baseline digest does not match the content.")
    if baseline.get("task_digest", _digest(task)) != _digest(task):
        _fail("BASELINE_CONFLICT", "The task differs from the baseline task.")


def _component_index(snapshot: dict) -> dict:
    _rows(snapshot, "components")
    rows = _component_content(snapshot)["data"]
    result = {row["designator"]: row for row in rows}
    if len(result) != len(rows) or any(
        not isinstance(ref, str) or not ref for ref in result
    ):
        _fail(
            "AMBIGUOUS_COMPONENT",
            "The PCB contains a missing or repeated component designator.",
        )
    return result


def _ref_list(task: dict, field: str) -> set[str]:
    values = task.get(field, [])
    if not isinstance(values, list) or not all(
        isinstance(row, str) and row for row in values
    ):
        _fail("INVALID_TASK", f"Expected a list of component designators in {field}.")
    if len(values) != len(set(values)):
        _fail("INVALID_TASK", f"Duplicate designators in {field}.")
    return set(values)


def _task(task: dict, snapshot: dict) -> dict:
    if not isinstance(task, dict) or task.get("schema_version") != 1:
        _fail("INVALID_TASK", "Expected a placement task with schema_version 1.")
    unknown = task.keys() - {
        "schema_version",
        "movable",
        "fixed",
        "pad_pairs",
        "require_holes",
        "repour_moved_layers",
    }
    if unknown:
        _fail("INVALID_TASK", f"Unknown placement task fields: {sorted(unknown)}.")
    components = _component_index(snapshot)
    movable, fixed = _ref_list(task, "movable"), _ref_list(task, "fixed")
    if not movable or movable & fixed or (movable | fixed) - components.keys():
        _fail("INVALID_TASK", "Name existing, disjoint movable and fixed designators.")
    pairs = task.get("pad_pairs")
    if not isinstance(pairs, list) or not pairs:
        _fail("INVALID_TASK", "Name at least one pad pair to improve.")
    addressed = set()
    for pair in pairs:
        if not isinstance(pair, dict) or pair.keys() - {"from", "to", "max_mm"}:
            _fail(
                "INVALID_TASK",
                "Pad pairs require from and to endpoints and an optional max_mm.",
            )
        if "max_mm" in pair and (not _number(pair["max_mm"]) or pair["max_mm"] <= 0):
            _fail("INVALID_TASK", "max_mm must be positive.")
        endpoints = []
        for key in ("from", "to"):
            endpoint = pair.get(key)
            if (
                not isinstance(endpoint, dict)
                or endpoint.keys() != {"designator", "pad"}
                or not isinstance(endpoint["designator"], str)
                or endpoint["designator"] not in components
                or not isinstance(endpoint["pad"], str)
                or not endpoint["pad"]
            ):
                _fail(
                    "INVALID_TASK",
                    "Each endpoint needs an existing designator and pad number.",
                )
            endpoints.append(endpoint["designator"])
        if endpoints[0] == endpoints[1] or not movable.intersection(endpoints):
            _fail(
                "INVALID_TASK",
                "Each pad pair must cross components and involve a movable part.",
            )
        addressed.update(endpoints)
    if not movable <= addressed:
        _fail("INVALID_TASK", "Each movable component must occur in a pad pair.")
    for field in ("require_holes", "repour_moved_layers"):
        if type(task.get(field, False)) is not bool:
            _fail("INVALID_TASK", f"{field} must be a boolean.")
    if task.get("require_holes"):
        from .layout_render import hole_coverage

        coverage = hole_coverage(snapshot)
        if coverage["status"] == "partial":
            _fail(
                "INCOMPLETE_LAYOUT",
                "The task requires complete hole coverage. " + coverage["message"],
            )
    return {
        "movable": movable,
        "fixed": fixed,
        "pad_pairs": pairs,
        "repour_moved_layers": task.get("repour_moved_layers", False),
    }


def _pair_pad(pads: dict, endpoint: dict) -> dict:
    matches = pads.get((endpoint["designator"], endpoint["pad"]), [])
    if len(matches) != 1:
        _fail(
            "AMBIGUOUS_PAD",
            f"Expected one physical pad for {endpoint}, found {len(matches)}.",
        )
    return matches[0]


def _measure(snapshot: dict, pairs: list, positions: dict | None = None) -> list:
    refs = {row["id"]: ref for ref, row in _component_index(snapshot).items()}
    pads: dict[tuple, list] = {}
    for row in _rows(snapshot, "pads"):
        ref = refs.get(row["component_id"])
        if ref is not None:
            pads.setdefault((ref, row["number"]), []).append(row)
    result = []
    for pair in pairs:
        a, b = (_pair_pad(pads, pair[key]) for key in ("from", "to"))
        ap = (a["x"], a["y"])
        bp = (b["x"], b["y"])
        if positions is not None:
            ap = positions.get(a["id"], ap)
            bp = positions.get(b["id"], bp)
        result.append(pair | {"distance_mm": round(math.dist(ap, bp) * _MIL_MM, 6)})
    return result


def _measure_diff(before: list, after: list) -> list:
    result = []
    for old, new in zip(before, after, strict=True):
        distance = new["distance_mm"]
        change = round(distance - old["distance_mm"], 6)
        satisfied = distance <= new["max_mm"] if "max_mm" in new else change < 0
        result.append(
            new
            | {
                "before_mm": old["distance_mm"],
                "change_mm": change,
                "satisfied": satisfied,
            }
        )
    return result


def _pose(row: dict) -> dict:
    return {key: row[key] for key in ("x", "y", "rotation", "side", "locked")}


def _matches(a: dict, b: dict) -> bool:
    return (
        abs(a["x"] - b["x"]) <= _POSE_EPS
        and abs(a["y"] - b["y"]) <= _POSE_EPS
        and abs((a["rotation"] - b["rotation"] + 180) % 360 - 180) <= _POSE_EPS
        and a["side"] == b["side"]
        and a["locked"] == b["locked"]
    )


def _rotation(x: float, y: float, angle: float) -> tuple[float, float]:
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return x * c - y * s, x * s + y * c


def _moved(point: tuple[float, float], old: dict, new: dict) -> tuple[float, float]:
    # The input is already mirrored for an existing bottom-side component.
    # A same-side move rotates the board-space offset by the native angle delta.
    dx, dy = _rotation(
        point[0] - old["x"], point[1] - old["y"], new["rotation"] - old["rotation"]
    )
    return new["x"] + dx, new["y"] + dy


def _moves(baseline: dict, task: dict, changes: dict) -> list:
    if not isinstance(changes, dict) or changes.keys() != {"baseline_digest", "moves"}:
        _fail("INVALID_PLACEMENT", "Expected baseline_digest and moves in placement.")
    if changes["baseline_digest"] != baseline["digest"]:
        _fail("BASELINE_CONFLICT", "The placement request refers to another baseline.")
    refs = _component_index(baseline)
    seen = set()
    requested = changes["moves"]
    if not isinstance(requested, list) or not requested:
        _fail("INVALID_PLACEMENT", "Supply at least one pose change.")
    result = []
    for move in requested:
        if not isinstance(move, dict) or move.keys() != {
            "designator",
            "expected",
            "pose",
        }:
            _fail(
                "INVALID_PLACEMENT", "Each move requires designator, expected and pose."
            )
        designator = move["designator"]
        if (
            not isinstance(designator, str)
            or designator not in task["movable"]
            or designator in seen
        ):
            _fail(
                "PLACEMENT_CONFLICT",
                f"Unauthorized or duplicate move for {designator!r}.",
            )
        seen.add(designator)
        now = _pose(refs[designator])
        if now["locked"] is not False:
            _fail("PLACEMENT_CONFLICT", f"{designator} is locked.")
        poses = []
        for name in ("expected", "pose"):
            value = move[name]
            if (
                not isinstance(value, dict)
                or value.keys() != {"x", "y", "rotation"}
                or not all(_number(n) for n in value.values())
                or any(abs(value[key]) > 1_000_000 for key in ("x", "y"))
            ):
                _fail(
                    "INVALID_PLACEMENT",
                    f"Expected finite native mil x/y and degree rotation for {designator}.",
                )
            poses.append(now | value | {"rotation": value["rotation"] % 360})
        expected, pose = poses
        if not _matches(now, expected):
            _fail(
                "PLACEMENT_CONFLICT",
                f"The expected old pose for {designator} differs from the baseline.",
            )
        if _matches(expected, pose):
            continue
        result.append(
            {
                "id": refs[designator]["id"],
                "designator": designator,
                "expected": expected,
                "pose": pose,
            }
        )
    return result


def _box(points: list) -> tuple[float, float, float, float]:
    return (
        min(p[0] for p in points),
        min(p[1] for p in points),
        max(p[0] for p in points),
        max(p[1] for p in points),
    )


def _collides(a: tuple, b: tuple, margin: float) -> bool:
    return (
        a[0] - margin < b[2]
        and a[2] + margin > b[0]
        and a[1] - margin < b[3]
        and a[3] + margin > b[1]
    )


def _corners(box: tuple) -> list[tuple[float, float]]:
    x1, y1, x2, y2 = box
    return [(x1, y1), (x1, y2), (x2, y2), (x2, y1)]


def _footprint_bounds(local: tuple, pose: dict) -> tuple:
    mirror = -1 if pose["side"] == "bottom" else 1
    points = [_rotation(mirror * x, y, pose["rotation"]) for x, y in _corners(local)]
    return _box([(x + pose["x"] * _MIL_MM, y + pose["y"] * _MIL_MM) for x, y in points])


def _inside(point: tuple, ring: list) -> bool:
    x, y = point
    return (
        sum(
            (a[1] > y) != (b[1] > y)
            and x < a[0] + (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1])
            for a, b in pairwise(ring)
        )
        % 2
        == 1
    )


def _cross(a: tuple, b: tuple, c: tuple) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _intersects(a: tuple, b: tuple, c: tuple, d: tuple) -> bool:
    return (
        _cross(a, b, c) * _cross(a, b, d) <= 0
        and _cross(c, d, a) * _cross(c, d, b) <= 0
        and _collides(_box([a, b]), _box([c, d]), 1e-9)
    )


def _clear_outline(box: tuple, ring: list, clearance: float) -> bool:
    a, b, c, d = box
    corners = _corners((a - clearance, b - clearance, c + clearance, d + clearance))
    return all(_inside(point, ring) for point in corners) and not any(
        _intersects(p, q, r, s)
        for p, q in zip(corners, corners[1:] + corners[:1])
        for r, s in pairwise(ring)
    )


def _repour_signals(snapshot: dict, task: dict, moves: list) -> set[str] | None:
    if not task["repour_moved_layers"]:
        return None
    refs = {row["id"]: ref for ref, row in _component_index(snapshot).items()}
    pads: dict[tuple, list] = {}
    for pad in _rows(snapshot, "pads"):
        pads.setdefault((refs.get(pad["component_id"]), pad["number"]), []).append(pad)
    moved = {move["id"] for move in moves}
    signals = set()
    for pair in task["pad_pairs"]:
        a, b = (_pair_pad(pads, pair[key]) for key in ("from", "to"))
        if not a["net"] or a["net"] != b["net"]:
            _fail(
                "INVALID_TASK",
                "Each repour pad pair must identify the same assigned signal net.",
            )
        signals.update(pad["id"] for pad in (a, b) if pad["component_id"] in moved)
    return signals


def _check_geometry(
    snapshot: dict, moves: list, repour_signals: set[str] | None = None
) -> None:
    placement = _rows(snapshot, "placement")
    layout_rows = placement.get("components", {})
    footprints = placement.get("footprints", {})
    ring = _rows(snapshot, "outline")
    routing = _rows(snapshot, "routing")
    captures = placement.get("clearance", {})
    required = (
        "componentToBoardOutline",
        "componentToComponent",
        "componentToProhibitedRegion",
        "componentToFillRegion",
    )
    if not all(
        _number(captures.get(name)) and captures[name] >= 0 for name in required
    ):
        _fail("INCOMPLETE_LAYOUT", "Native component clearance rules are unavailable.")
    if not isinstance(routing.get("tracks"), list):
        _fail("INCOMPLETE_LAYOUT", "Native routing attachment summary is unavailable.")
    source_only = snapshot["sections"]["routing"].get("origin") == "native_pcb_source"
    if repour_signals is not None and not source_only:
        _fail(
            "INCOMPLETE_LAYOUT",
            "This repour requires corroborated native source copper.",
        )
    if not source_only and any(
        not isinstance(track.get("pads"), list) for track in routing["tracks"]
    ):
        _fail(
            "INCOMPLETE_LAYOUT",
            "A native track has missing pad attachment information.",
        )
    routed = {end[0] for track in routing["tracks"] for end in track.get("pads", [])}
    board_rows = _component_index(snapshot)
    by_ref = {move["designator"]: move for move in moves}
    boxes = {}
    baseline_boxes = {}
    for ref, component in board_rows.items():
        layout_ref = layout_rows.get(ref, {})
        native = footprints.get(layout_ref.get("footprint"), {}).get("bbox")
        try:
            x1, x2, y1, y2 = json.loads(native) if isinstance(native, str) else native
        except (TypeError, ValueError):
            _fail("INCOMPLETE_LAYOUT", f"No native footprint bounds for {ref}.")
        if not all(_number(n) for n in (x1, x2, y1, y2)) or x1 >= x2 or y1 >= y2:
            _fail("INCOMPLETE_LAYOUT", f"Invalid footprint bounds for {ref}.")

        local = (x1, y1, x2, y2)
        baseline_boxes[ref] = _footprint_bounds(local, component)
        boxes[ref] = (
            _footprint_bounds(local, by_ref[ref]["pose"])
            if ref in by_ref
            else baseline_boxes[ref]
        )

    def separation(a: tuple, b: tuple) -> float:
        return max(a[0] - b[2], b[0] - a[2], a[1] - b[3], b[1] - a[3])

    for ref in by_ref:
        if ref in routed:
            _fail("PLACEMENT_CONFLICT", f"{ref} has an attached existing trace.")
        box = boxes[ref]
        tolerance = snapshot["sections"]["outline"].get("tolerance_mm", 0)
        if not _clear_outline(
            box, ring, captures["componentToBoardOutline"] + tolerance
        ):
            _fail(
                "PLACEMENT_CONFLICT",
                f"{ref} extends beyond the board outline clearance.",
            )
        for other, other_box in boxes.items():
            if other == ref or board_rows[other]["side"] != board_rows[ref]["side"]:
                continue
            before_gap = separation(baseline_boxes[ref], baseline_boxes[other])
            after_gap = separation(box, other_box)
            if (
                after_gap < captures["componentToComponent"]
                and after_gap < before_gap - 1e-8
            ):
                _fail(
                    "PLACEMENT_CONFLICT",
                    f"{ref} and {other} conflict at the target footprint bounds.",
                )
        for name, clearance in (
            ("prohibitedRegions", "componentToProhibitedRegion"),
            ("fillRegions", "componentToFillRegion"),
        ):
            regions = placement.get(name)
            if not isinstance(regions, list):
                _fail("INCOMPLETE_LAYOUT", f"Missing native {name}.")
            for region in regions:
                if not _plain_ring(region.get("path")) or not isinstance(
                    region.get("layers"), list
                ):
                    _fail(
                        "INCOMPLETE_LAYOUT", f"Unsupported native geometry in {name}."
                    )
                if _SIDE[board_rows[ref]["side"]] in region["layers"] and _collides(
                    box, _box(region["path"]), captures[clearance]
                ):
                    _fail(
                        "PLACEMENT_CONFLICT",
                        f"{ref} conflicts with a native {name} shape.",
                    )
    if source_only:
        from .layout_copper import check_source_copper

        check_source_copper(snapshot, moves, repour_signals)


def _preview(baseline: dict, task: dict, changes: dict) -> tuple[dict, list]:
    _validate_baseline(baseline, task)
    parsed = _task(task, baseline)
    moves = _moves(baseline, parsed, changes)
    if moves:
        _check_geometry(baseline, moves, _repour_signals(baseline, parsed, moves))
    ids = {move["id"]: move for move in moves}
    predicted = {}
    for pad in _rows(baseline, "pads"):
        if move := ids.get(pad["component_id"]):
            predicted[pad["id"]] = _moved(
                (pad["x"], pad["y"]), move["expected"], move["pose"]
            )
    before = _measure(baseline, parsed["pad_pairs"])
    distances = _measure_diff(
        before, _measure(baseline, parsed["pad_pairs"], predicted)
    )
    return {
        "operation_id": _digest(
            {"target": baseline["target"], "task": task, "changes": changes}
        ),
        "target": baseline["target"],
        "status": "preview"
        if all(row["satisfied"] for row in distances)
        else "conflict",
        "moves": moves,
        "measurements": distances,
        "write_calls": 0,
    }, moves


def _source_preserved(
    before: dict, after: dict, moves: list, accepted_pours: set[str] = frozenset()
) -> list:
    allowed = {move["id"] for move in moves}

    def protected(snapshot: dict) -> dict:
        retained = {}
        for key, row in _rows(snapshot, "source_records").items():
            if key in accepted_pours:
                continue
            kind, primitive = json.loads(key)
            moved_component = kind == "COMPONENT" and primitive in allowed
            moved_text = kind == "ATTR" and row.get("parentId") in allowed
            fields = {"x", "y", "angle"} if moved_component or moved_text else set()
            retained[key] = {k: v for k, v in row.items() if k not in fields}
        return retained

    a, b = protected(before), protected(after)
    return [
        json.loads(key)
        for key in sorted(a.keys() | b.keys())
        if a.get(key) != b.get(key)
    ]


def _verify(before: dict, after: dict, task: dict, moves: list | None) -> dict:
    _validate_baseline(before, task)
    if after["status"] != "complete":
        return {
            "status": "verification_failed",
            "missing": [
                key
                for key, section in after["sections"].items()
                if section["status"] not in ("read", "empty")
            ],
        }
    parsed = _task(task, before)
    old, new = map(_component_index, (before, after))
    if moves is None:
        moves = [
            {
                "id": old[ref]["id"],
                "designator": ref,
                "expected": _pose(old[ref]),
                "pose": _pose(new[ref]),
            }
            for ref in sorted(parsed["movable"] & new.keys())
            if not _matches(old[ref], new[ref])
        ]
        _check_geometry(before, moves, _repour_signals(before, parsed, moves))
    expected = {move["designator"]: move for move in moves}
    differences = {}
    refs = []
    for ref in sorted(old.keys() | new.keys()):
        if ref not in old or ref not in new:
            refs.append(ref)
            continue
        pose = expected[ref]["pose"] if ref in expected else old[ref]
        actual = new[ref]
        if (
            not _matches(pose, actual)
            or actual["locked"] != old[ref]["locked"]
            or (actual["id"], actual["footprint"])
            != (old[ref]["id"], old[ref]["footprint"])
        ):
            refs.append(ref)
    if refs:
        differences["components"] = refs

    a, b = (
        {pad["id"]: pad for pad in _rows(state, "pads")} for state in (before, after)
    )
    moved = {move["id"]: move for move in moves}
    pads_changed = []
    for key in sorted(a.keys() | b.keys()):
        if key not in a or key not in b:
            pads_changed.append(key)
            continue
        first, second = a[key], b[key]
        point = (first["x"], first["y"])
        rotation = first["rotation"]
        if first["component_id"] in moved:
            change = moved[first["component_id"]]
            point = _moved(point, change["expected"], change["pose"])
            rotation += change["pose"]["rotation"] - change["expected"]["rotation"]
        tolerance = _PAD_EPS if first["component_id"] in moved else _POSE_EPS
        if (
            any(
                first[field] != second[field]
                for field in ("net", "number", "layer", "component_id")
            )
            or math.dist(point, (second["x"], second["y"])) > tolerance
            or abs((rotation - second["rotation"] + 180) % 360 - 180) > tolerance
        ):
            pads_changed.append(key)
    if pads_changed:
        differences["pads"] = pads_changed

    repour = None
    accepted_pours = set()
    if parsed["repour_moved_layers"] and moves:
        from .layout_copper import verify_repoured_source

        accepted_pours, repour = verify_repoured_source(
            before,
            after,
            moves,
            _repour_signals(before, parsed, moves),
        )
        if repour["status"] != "verified":
            differences["repour_geometry"] = repour
    source_changed = _source_preserved(before, after, moves, accepted_pours)
    if source_changed:
        differences["source_records"] = source_changed
    for key in ("rules", "origin", "outline"):
        if _rows(before, key) != _rows(after, key):
            differences[key] = "changed"
    pad_geometry = lambda state: {
        row["id"]: row for row in _rows(state, "pad_geometry")
    }
    if pad_geometry(before) != pad_geometry(after):
        differences["pad_geometry"] = "changed"
    earlier_footprints = before["sections"].get("footprint_sources", {})
    if earlier_footprints.get("status") == "read":
        from .footprint_holes import footprint_content

        latest_footprints = after["sections"].get("footprint_sources", {})
        if footprint_content(earlier_footprints) != footprint_content(
            latest_footprints
        ):
            differences["footprint_sources"] = "changed or missing"
    old_violations, new_violations = (_rows(state, "drc") for state in (before, after))

    def drc_key(row, pads):
        # The native unconnected-pad marker follows its pad center after placement.
        pad = pads.get(row.get("obj1"))
        position = row.get("position")
        if (
            row.get("errorType") == "No Connection"
            and row.get("obj1Type") == "SMD Pad"
            and not row.get("obj2")
            and pad
            and pad["component_id"] in moved
            and isinstance(position, dict)
            and position.keys() == {"x", "y"}
            and all(isinstance(value, (float, int)) for value in position.values())
            and math.hypot(position["x"] - pad["x"], position["y"] - pad["y"])
            <= _PAD_EPS
        ):
            return _digest({k: v for k, v in row.items() if k != "position"})
        return _digest(row)

    old_counts = Counter(drc_key(row, a) for row in old_violations)
    new_counts = Counter(drc_key(row, b) for row in new_violations)
    introduced = new_counts - old_counts
    if introduced:
        remaining = introduced.copy()
        differences["new_drc_violations"] = []
        for row in new_violations:
            key = drc_key(row, b)
            if remaining[key]:
                differences["new_drc_violations"].append(row)
                remaining[key] -= 1
    route = lambda state: _rows(state, "routing")
    for field in ("tracks", "vias"):
        if route(before).get(field) != route(after).get(field):
            differences[f"routing_{field}"] = "changed"
    distances = _measure_diff(
        _measure(before, parsed["pad_pairs"]), _measure(after, parsed["pad_pairs"])
    )
    result = {
        "status": "verified"
        if not differences and all(row["satisfied"] for row in distances)
        else "verification_failed",
        "differences": differences,
        "measurements": distances,
        "drc": {"before": old_violations, "after": new_violations},
        "snapshot_digest": after["digest"],
    }
    if repour is not None:
        result["repour"] = repour
    return result


@contextmanager
def _owned_session(client, path: Path):
    session = client.open_project(path)["session"]
    try:
        yield session
    finally:
        client.close_project(session)


def _local_path(value: Any) -> Path:
    if not isinstance(value, (str, Path)) or not value:
        _fail("UNSUPPORTED_PROJECT", "A saved local project path is required.")
    path = Path(value).expanduser().absolute()
    if path.suffix.lower() not in {".eprj2", ".eprj3"}:
        _fail(
            "UNSUPPORTED_PROJECT", "Expected a packed .eprj2 or folder .eprj3 project."
        )
    return path


def _folder_files(root: Path) -> dict[str, str]:
    files = {}
    for item in root.rglob("*"):
        if item.is_symlink() or not (item.is_file() or item.is_dir()):
            _fail(
                "UNSUPPORTED_PROJECT",
                f"Unsupported entry in the project folder: {item}.",
            )
        if item.is_file():
            with item.open("rb") as stream:
                files[item.relative_to(root).as_posix()] = hashlib.file_digest(
                    stream, "sha256"
                ).hexdigest()
    return files


def _copy_saved(source: Path, output: Path) -> None:
    import shutil
    import sqlite3

    if not source.is_file():
        _fail("UNSUPPORTED_PROJECT", f"Cannot read saved project {source}.")
    if source.suffix.lower() == ".eprj3":
        root = source.parent
        if source.is_symlink() or root.is_symlink() or root.name != source.stem:
            _fail(
                "UNSUPPORTED_PROJECT",
                "Expected a folder containing its same-named project manifest.",
            )
        if output.parent.resolve().is_relative_to(root.resolve()):
            _fail("OUTPUT_CONFLICT", "Choose an output outside the source project.")
        before = _folder_files(root)
        shutil.copytree(root, output.parent, symlinks=True)
        if _folder_files(output.parent) != before or _folder_files(root) != before:
            _fail("BASELINE_CONFLICT", "The folder project changed during the copy.")
        return
    try:
        # Back up a consistent packed file, including any committed WAL contents.
        from contextlib import closing

        with closing(
            sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        ) as reader:
            if reader.execute("PRAGMA quick_check").fetchone() != ("ok",):
                _fail(
                    "INCOMPLETE_LAYOUT", f"SQLite integrity check failed for {source}."
                )
            with closing(sqlite3.connect(output, timeout=5)) as writer:
                reader.backup(writer)
    except sqlite3.Error as error:
        raise EasyEDAError(
            "UNSUPPORTED_PROJECT", f"Cannot read the packed project. {error}"
        ) from error


def _reopened_snapshot(client, path: Path, target: dict, task: dict) -> dict:
    with _owned_session(client, path) as session:
        return layout_snapshot(
            client, session, **_mapped_target(client, session, target), task=task
        )


def _mapped_target(client, session: str, target: dict) -> dict:
    # Local packed project IDs are path-specific. The expected Board and PCB
    # identity and a complete design digest bind the saved copy to the baseline.
    tree = client.inspect_project(session)
    matches = [
        pcb
        for board in tree["boards"]
        if board["name"] == target["board"]
        for pcb in board["pcbs"]
        if pcb["uuid"] == target["pcb"]
    ]
    if len(matches) != 1:
        _fail(
            "TARGET_MISMATCH",
            f"Could not uniquely map {target['board']} / {target['pcb']} in the saved copy.",
        )
    return target | {"project": tree["project"]["uuid"]}


def place(
    client,
    *,
    baseline: dict,
    task: dict,
    changes: dict,
    output: str | Path | None = None,
) -> dict:
    """Preview a move or validate and publish a separately saved, exclusive copy."""
    result, moves = _preview(baseline, task, changes)
    if output is None or result["status"] == "conflict":
        return result

    target = baseline["target"]
    source = _local_path(baseline["source"].get("path"))
    folder = source.suffix.lower() == ".eprj3"
    output = Path(output).expanduser().absolute()
    if folder:
        if output.suffix.lower() in {
            ".eprj2",
            ".eprj3",
        } or output.resolve().is_relative_to(source.parent.resolve()):
            _fail(
                "OUTPUT_CONFLICT",
                "Supply a separate result directory for a folder project.",
            )
        published = output / source.stem / source.name
    else:
        if output.suffix.lower() != ".eprj2":
            _fail(
                "UNSUPPORTED_PROJECT", "Supply an .eprj2 output for a packed project."
            )
        published = output
    if source.resolve() == published.resolve() or output.is_symlink():
        _fail("OUTPUT_CONFLICT", "Provide an independent output path.")

    with tempfile.TemporaryDirectory(
        prefix=".easyeda-placement-", dir=output.parent
    ) as directory:
        staging = Path(directory)
        candidate = (
            staging / source.stem / source.name if folder else staging / output.name
        )

        def existing_copy(destination: Path) -> dict:
            if output.is_symlink() or not published.is_file():
                _fail(
                    "OUTPUT_CONFLICT",
                    f"The output already exists without a verified project at {published}.",
                )
            _copy_saved(published, destination)
            state = _reopened_snapshot(client, destination, target, task)
            verification = _verify(baseline, state, task, moves)
            matched = verification["status"] == "verified"
            return result | {
                "status": "already_applied" if matched else "conflict",
                "verification": verification,
                "artifacts": {"project": str(published)} if matched else {},
            }

        if output.exists():
            return existing_copy(candidate)
        _copy_saved(source, candidate)
        with _owned_session(client, candidate) as session:
            candidate_target = _mapped_target(client, session, target)
            disk = layout_snapshot(client, session, **candidate_target, task=task)
            if disk["digest"] != baseline["digest"]:
                return result | {
                    "status": "conflict",
                    "message": "The saved source does not match the captured baseline.",
                    "actual_digest": disk["digest"],
                }
            edit = client._invoke(
                session,
                "layout.js",
                {
                    "operation": "apply",
                    **candidate_target,
                    "moves": moves,
                    "repour_moved_layers": task.get("repour_moved_layers", False),
                },
            )
        if edit.get("status") not in ("saved", "already_at_target"):
            _fail("PLACEMENT_FAILED", "The editor did not confirm placement.")
        after = _reopened_snapshot(client, candidate, target, task)
        verified = _verify(baseline, after, task, moves)
        result |= {
            "status": verified["status"],
            "verification": verified,
            "write_calls": edit["write_calls"],
            "repoured_layers": edit.get("repoured_layers", []),
        }
        if verified["status"] != "verified":
            return result

        try:
            if folder:
                # Reserve a new output; rename the complete project into it in one operation.
                output.mkdir()
                candidate.parent.rename(published.parent)
            else:
                publish = staging / "verified.eprj2"
                _copy_saved(candidate, publish)
                published.hardlink_to(publish)
        except FileExistsError:
            retry = (
                staging / "retry" / source.stem / source.name
                if folder
                else staging / "retry.eprj2"
            )
            if folder:
                retry.parent.parent.mkdir(parents=True, exist_ok=True)
            return existing_copy(retry)
    return result | {"artifacts": {"project": str(published)}}


def check_layout(
    client,
    session: str,
    *,
    project: str,
    board: str,
    pcb: str,
    baseline: dict,
    task: dict,
    reopen: bool = False,
    render_top: str | Path | None = None,
) -> dict:
    """Compare a current or independently reopened board against its placement baseline."""
    target = {"project": project, "board": board, "pcb": pcb}
    if any(
        baseline.get("target", {}).get(key) != target[key] for key in ("board", "pcb")
    ):
        _fail("TARGET_MISMATCH", "The baseline identifies a different PCB.")
    if reopen:
        if _mapped_target(client, session, target) != target:
            _fail(
                "TARGET_MISMATCH",
                "The selected project UUID differs from the current local session.",
            )
        path = _local_path(client._sessions().get(session, {}).get("path"))
        with tempfile.TemporaryDirectory(prefix="easyeda-reopen-") as directory:
            copy = (
                Path(directory) / path.stem / path.name
                if path.suffix.lower() == ".eprj3"
                else Path(directory) / path.name
            )
            _copy_saved(path, copy)
            after = _reopened_snapshot(client, copy, target, task)
    else:
        after = layout_snapshot(client, session, **target, task=task)
    result = _verify(baseline, after, task, moves=None) | {
        "target": target,
        "reopened": reopen,
    }
    if render_top is not None:
        from .layout_render import render_snapshot

        render = render_snapshot(after, side="top", output=render_top)
        result["render"] = render
        if render["status"] != "complete":
            result["status"] = "verification_failed"
    return result


def render_layout(
    client,
    session: str,
    *,
    project: str,
    board: str,
    pcb: str,
    side: str,
    output: str | Path,
) -> dict:
    """Render the selected board's captured native geometry."""
    from .layout_render import render_snapshot

    return render_snapshot(
        layout_snapshot(client, session, project=project, board=board, pcb=pcb),
        side=side,
        output=output,
    )
