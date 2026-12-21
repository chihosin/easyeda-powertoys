"""Verify native route imports and measure physical board clearances."""

from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import dataclass
from itertools import combinations, pairwise
from typing import TYPE_CHECKING, Any

from ._desktop import EasyEDAError
from .layout import (
    _inside,
    _intersects,
    _native_path,
    _plain_ring,
    _point_segment_distance,
)

if TYPE_CHECKING:
    from .copper import CopperBoard


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise EasyEDAError("ROUTE_VERIFICATION_FAILED", message)


def _coverage(board: dict[str, Any]) -> None:
    copper = [l["layerId"] for l in board["stackup"]["layers"] if l["kind"] == "copper"]
    _require(copper == [1, 2], f"Expected top and bottom copper. Read {copper}.")
    _require(bool(board["outline"]), "Board outline unavailable.")
    unsupported = {k: v for k, v in board["unsupported"].items() if v}
    _require(not unsupported, f"Unqualified copper or constraints: {unsupported}.")
    drc = board["drc"]
    _require(
        drc["state"] in {"passed", "failed"} and drc["failedItems"] == 0,
        f"Incomplete native DRC: {drc['state']}, failedItems={drc['failedItems']}.",
    )
    _require(
        len(drc["violations"]) == drc["totalCount"], "DRC violation count mismatch."
    )
    groups = {group["name"] for group in drc["groups"]}
    required = {
        "Physical Error",
        "Connection Error",
        "Clearance Error",
        "Netlist Error",
    }
    _require(required <= groups, f"DRC groups missing: {sorted(required - groups)}.")


def _pads(board: dict[str, Any], net: str) -> list[dict[str, Any]]:
    return [p for p in board["pads"] if p["Net"] == net]


def _net_names(net: str | tuple[str, ...]) -> tuple[str, ...]:
    return (net,) if isinstance(net, str) else net


def _pad_layers(pad: dict) -> frozenset[int]:
    if pad["Layer"] == 12 and pad.get("Metallization") is True and pad.get("Hole"):
        return frozenset((1, 2))
    _require(pad["Layer"] in (1, 2), f"Unsupported pad span on {pad['PrimitiveId']}.")
    return frozenset((pad["Layer"],))


def check_baseline(before: dict[str, Any], net: str | tuple[str, ...]) -> None:
    _coverage(before)
    for name in _net_names(net):
        pads = _pads(before, name)
        ids = {pad["PrimitiveId"] for pad in pads}
        _require(
            len(pads) >= 2 and len(ids) == len(pads),
            f"{name}: expected at least two distinct physical pads.",
        )
        for pad in pads:
            _pad_layers(pad)
        _require(
            any(row["net"] == name for row in before["ratlines"]),
            f"{name}: expected an open native ratline for pads {sorted(ids)}.",
        )
    _obstacles(before)


def _shape(row: dict) -> str:
    shape = {k: v for k, v in row.items() if k != "PrimitiveId"}
    if "StartX" in shape:
        shape["ends"] = sorted(
            [
                (shape.pop("StartX"), shape.pop("StartY")),
                (shape.pop("EndX"), shape.pop("EndY")),
            ]
        )
    return json.dumps(shape, sort_keys=True)


def _geometry(
    rows: list[dict[str, Any]], *, exclude: frozenset[str] = frozenset()
) -> Counter:
    return Counter(_shape(row) for row in rows if row.get("Net") not in exclude)


def _added(before: list[dict], after: list[dict]) -> list[dict]:
    remaining = _geometry(after) - _geometry(before)
    added = []
    for row in after:
        key = _shape(row)
        if remaining[key]:
            remaining[key] -= 1
            added.append(row)
    return added


_Point = tuple[float, float]


@dataclass(frozen=True)
class _Copper:
    id: str
    layers: frozenset[int]
    start: _Point
    end: _Point
    radius: float = 0.0


def _distance(a: _Point, b: _Point, c: _Point, d: _Point) -> float:
    if _intersects(a, b, c, d):
        return 0.0
    return min(
        _point_segment_distance(a, c, d),
        _point_segment_distance(b, c, d),
        _point_segment_distance(c, a, b),
        _point_segment_distance(d, a, b),
    )


def _copper(lines: list[dict], vias: list[dict], *, editable: bool) -> list[_Copper]:
    result = []
    for line in lines:
        _require(
            line["Layer"] in (1, 2)
            and line["LineWidth"] > 0
            and (not editable or line["PrimitiveLock"] is False),
            f"Unexpected layer, width, or lock on {line['PrimitiveId']}.",
        )
        result.append(
            _Copper(
                line["PrimitiveId"],
                frozenset((line["Layer"],)),
                (line["StartX"], line["StartY"]),
                (line["EndX"], line["EndY"]),
                line["LineWidth"] / 2,
            )
        )
    for via in vias:
        _require(
            via["ViaType"] == 0
            and via["Diameter"] > via["HoleDiameter"] > 0
            and (not editable or via["PrimitiveLock"] is False),
            f"Unsupported via geometry or lock on {via['PrimitiveId']}.",
        )
        point = via["X"], via["Y"]
        result.append(
            _Copper(
                via["PrimitiveId"], frozenset((1, 2)), point, point, via["Diameter"] / 2
            )
        )
    return result


@dataclass(frozen=True)
class Obstacle:
    id: str
    layers: frozenset[int]
    shape: tuple


def _obstacles(board: dict) -> list[Obstacle]:
    obstacles = []
    for row in board.get("holes", []) + board.get("regions", []):
        layers = frozenset((1, 2) if row["Layer"] == 12 else (row["Layer"],))
        _require(
            layers <= {1, 2}, f"Unsupported obstacle layer on {row['PrimitiveId']}."
        )
        paths = row["path"]
        if paths and not isinstance(paths[0], list):
            paths = [paths]
        _require(bool(paths), f"Missing obstacle geometry on {row['PrimitiveId']}.")
        for path in paths:
            if path[0] == "CIRCLE" and len(path) == 4 and path[3] > 0:
                shape = tuple(path)
            else:
                points = [list(point) for point in _native_path(path)]
                _require(
                    _plain_ring(points),
                    f"Unsupported obstacle geometry on {row['PrimitiveId']}.",
                )
                shape = tuple(tuple(point) for point in points)
            obstacles.append(Obstacle(row["PrimitiveId"], layers, shape))
    return obstacles


def _overlaps(copper: _Copper, obstacle: Obstacle) -> bool:
    if not copper.layers & obstacle.layers:
        return False
    if obstacle.shape[0] == "CIRCLE":
        _, x, y, radius = obstacle.shape
        return (
            _point_segment_distance((x, y), copper.start, copper.end)
            < radius + copper.radius - 1e-6
        )
    ring = obstacle.shape
    return (
        _inside(copper.start, ring)
        or _inside(copper.end, ring)
        or any(
            _distance(copper.start, copper.end, a, b) < copper.radius - 1e-6
            for a, b in pairwise(ring)
        )
    )


def _visit_graph(parts: list[_Copper]) -> set[int]:
    graph = [set() for _ in parts]
    # This tolerance covers the canvas pad API's rounded 0.1 mil centers.
    for a, b in combinations(range(len(parts)), 2):
        first, second = parts[a], parts[b]
        if (
            first.layers & second.layers
            and _distance(first.start, first.end, second.start, second.end) <= 0.15
        ):
            graph[a].add(b)
            graph[b].add(a)
    seen, stack = {0}, [0]
    while stack:
        for point in graph[stack.pop()] - seen:
            seen.add(point)
            stack.append(point)
    return seen


def _connected(
    before: dict, after: dict, net: str, obstacles: list[Obstacle], outline: list
) -> dict:
    endpoints = _pads(after, net)
    lines = [row for row in after["lines"] if row["Net"] == net]
    vias = [row for row in after["vias"] if row["Net"] == net]
    added_lines, added_vias = (
        _added(before[key], rows) for key, rows in (("lines", lines), ("vias", vias))
    )
    for part in _copper(added_lines, added_vias, editable=True):
        if outline:
            _require(
                _inside(part.start, outline)
                and _inside(part.end, outline)
                and all(
                    _distance(part.start, part.end, a, b) >= part.radius - 1e-6
                    for a, b in pairwise(outline)
                ),
                f"{net}: {part.id} extends outside the board outline.",
            )
        for obstacle in obstacles:
            _require(
                not _overlaps(part, obstacle),
                f"{net}: {part.id} overlaps obstacle {obstacle.id}.",
            )
    parts = _copper(lines, vias, editable=False) + [
        _Copper(p["PrimitiveId"], _pad_layers(p), (p["X"], p["Y"]), (p["X"], p["Y"]))
        for p in endpoints
    ]
    seen = _visit_graph(parts)
    _require(
        bool(added_lines) and len(seen) == len(parts),
        f"{net}: editable copper misses physical endpoints or branches {[part.id for i, part in enumerate(parts) if i not in seen]}.",
    )
    return {
        "net": net,
        "pads": [p["PrimitiveId"] for p in endpoints],
        "endpoints_mil": [(p["Layer"], p["X"], p["Y"]) for p in endpoints],
        "added_lines": added_lines,
        "added_vias": added_vias,
        "length_mil": sum(
            math.hypot(row["EndX"] - row["StartX"], row["EndY"] - row["StartY"])
            for row in lines
        ),
    }


def verify_route(
    before: dict[str, Any], after: dict[str, Any], net: str | tuple[str, ...]
) -> dict[str, Any]:
    """Require copper linking all authorized physical pads, with preserved constraints and zero DRC."""
    check_baseline(before, net)
    _coverage(after)
    names = _net_names(net)
    for key in ("stackup", "outline", "rules", "holes", "regions", "pours", "origin"):
        _require(
            before.get(key) == after.get(key),
            f"Native {key} changed during SES import.",
        )
    for key in ("pads", "components", "lines", "vias"):
        excluded = frozenset(names) if key in ("lines", "vias") else frozenset()
        old, new = (
            _geometry(state[key], exclude=excluded) for state in (before, after)
        )
        _require(
            old == new,
            f"Protected {key} differ: removed {dict(old - new)}, added {dict(new - old)}.",
        )
        _require(
            not (_geometry(before[key]) - _geometry(after[key])),
            f"Original {key} changed.",
        )
    for pour in before.get("pours", []):
        _require(
            any(
                row["PourPrimitiveId"] == pour["PrimitiveId"] and row["fills"]
                for row in after.get("poured", [])
            ),
            f"No persisted copper after rebuilding pour {pour['PrimitiveId']}.",
        )
        if pour["Net"] not in names:
            old, new = (
                [
                    row
                    for row in state.get("poured", [])
                    if row["PourPrimitiveId"] == pour["PrimitiveId"]
                ]
                for state in (before, after)
            )
            _require(old == new, f"Protected pour {pour['PrimitiveId']} changed.")
    obstacles = _obstacles(before)
    outline = (
        _native_path(before["outline"][0]["path"])
        if len(before["outline"]) == 1
        else []
    )
    _require(
        _plain_ring([list(point) for point in outline]),
        "A closed native board outline is required.",
    )
    proofs = {
        name: _connected(before, after, name, obstacles, outline) for name in names
    }
    _require(not after["ratlines"], f"Native ratlines remain: {after['ratlines']}.")
    _require(
        after["drc"]["state"] == "passed" and after["drc"]["totalCount"] == 0,
        f"Native DRC did not pass: {after['drc']['violations']}.",
    )
    return {
        **(proofs[names[0]] if len(names) == 1 else {}),
        "nets": proofs,
        "protected_lines": sum(row["Net"] not in names for row in before["lines"]),
        "protected_vias": sum(row["Net"] not in names for row in before["vias"]),
        "obstacles": sorted({obstacle.id for obstacle in obstacles}),
        "pours": len(after.get("poured", [])),
        "ratlines": 0,
        "drc": after["drc"]["state"],
        "violations": 0,
    }


def check_spacing(
    board: CopperBoard,
    minimum_mm: float,
    *,
    net: str | None = None,
    peer: str | None = None,
) -> dict[str, Any]:
    """Measure coplanar copper after drilling, against a caller-supplied limit.

    Include every below-limit fragment pair, plus contact even at a zero limit.
    The minimum is measured across the requested scope without a search cutoff.
    Unassigned copper is treated as a separate obstacle, never as a known net.
    """
    return _spacing(
        board.conductors(), board.layers, board.evidence, minimum_mm, net, peer
    )


def check_plan_spacing(
    design, minimum_mm: float, *, net=None, peer=None
) -> dict[str, Any]:
    """Compare unfilled envelopes before drilling and clipping. Never accepts a board."""
    from .geometry import plan_features

    items = (
        (f.net, layer, f.geometry, f.name, f.kind)
        for f in plan_features(design)
        if f.kind not in ("opening", "hole")
        for layer in f.layers
    )
    result = _spacing(items, design.layers, "plan", minimum_mm, net, peer)
    result["excluded"].extend(["pours", "drilling", "board clipping", "keepouts"])
    return result


def _spacing(items, layers, evidence, minimum_mm, net, peer):
    from shapely import STRtree
    from shapely.ops import nearest_points

    if (
        type(minimum_mm) not in (int, float)
        or not math.isfinite(minimum_mm)
        or minimum_mm < 0
    ):
        raise ValueError("Expected a finite non-negative spacing in mm")
    if any(
        n is not None and (not isinstance(n, str) or not n) for n in (net, peer)
    ) or (peer is not None and (net is None or net == peer)):
        raise ValueError("Specify one network or two distinct networks")

    fragments = list(items)
    conflicts = []
    closest = None
    for layer in layers:
        items = [
            (i, f)
            for i, f in enumerate(fragments)
            if f[1] == layer and (peer is None or f[0] in (net, peer))
        ]
        if len(items) < 2:
            continue
        if net is not None:
            items.sort(key=lambda item: item[1][0] != net)
        tree = STRtree([f[2] for _, f in items])
        for i, (first, (a, _, left, name, kind)) in enumerate(items):
            if net is not None and a != net:
                break
            indices = (
                range(i + 1, len(items))
                if closest is None
                else sorted(
                    tree.query(
                        left,
                        predicate="dwithin",
                        distance=max(minimum_mm, closest["mm"]),
                    )
                )
            )
            for j in indices:
                if j <= i:
                    continue
                second, (b, _, right, other, other_kind) = items[j]
                if a and a == b:
                    continue
                gap = left.distance(right)
                violation = gap == 0 or (
                    gap < minimum_mm
                    and not math.isclose(gap, minimum_mm, rel_tol=0, abs_tol=1e-12)
                )
                if not violation and closest and gap >= closest["mm"]:
                    continue
                overlap = 0.0
                if gap == 0:
                    common = left.intersection(right)
                    overlap = common.area
                    p = q = common.representative_point()
                else:
                    p, q = nearest_points(left, right)
                finding = {
                    "objects": [name, other],
                    "fragments": [first, second],
                    "kinds": [kind, other_kind],
                    "nets": [a, b],
                    "layer": layer,
                    "points": [list(p.coords[0]), list(q.coords[0])],
                    "mm": gap,
                    "overlap_mm2": overlap,
                    "type": "bridge"
                    if overlap
                    else "contact"
                    if gap == 0
                    else "spacing",
                }
                if violation:
                    conflicts.append(finding)
                if not closest or gap < closest["mm"]:
                    closest = finding
    return {
        "status": "unresolved"
        if closest is None
        else "conflicts"
        if conflicts
        else "checked",
        "scope": {"net": net, "peer": peer, "layers": list(layers)},
        "evidence": evidence,
        "rule": {"source": "caller", "minimum_mm": minimum_mm},
        "minimum": closest,
        "conflicts": conflicts,
        "unresolved": ["No comparable copper fragments on a common layer"]
        if closest is None
        else [],
        "excluded": ["same-net copper", "vertical clearance", "mask", "native DRC"],
    }


def plan_size_conflicts(design, rule_set):
    """Check planned widths and through-via diameters against Pro net-wide rules.

    Does not cover annular rings, spacing, hole analysis or native DRC.
    """
    from .copper import CopperBoard
    from .electrical import route_sizes

    board = CopperBoard.plan_geometry(design)
    rules = {
        net: route_sizes(rule_set, net)
        for net in sorted({o.net for o in (*board.traces, *board.vias)})
    }
    hits = []
    seen = set()
    for items, field in (
        (board.traces, "width"),
        (board.vias, "diameter"),
        (board.vias, "drill"),
    ):
        dimension = field + "_mm"
        for item in items:
            key = (item.primitive_id, dimension)
            if item.primitive_id and key in seen:
                continue
            seen.add(key)
            value = getattr(item, field)
            rule = rules[item.net][dimension]
            # Ignore only binary floating-point roundoff at the endpoints.
            if (
                not math.nextafter(rule["min"], -math.inf)
                <= value
                <= math.nextafter(rule["max"], math.inf)
            ):
                hits.append(
                    {
                        "id": item.primitive_id,
                        "net": item.net,
                        "dimension": dimension,
                        "mm": value,
                        **rule,
                    }
                )
    return hits
