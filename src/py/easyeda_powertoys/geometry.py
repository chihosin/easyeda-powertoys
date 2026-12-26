"""Geometric queries for project scripts. No net classes, topology or score defaults."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations, pairwise

from shapely import LineString, Point, STRtree, get_parts, union_all
from shapely.ops import nearest_points

from .copper import CopperBoard, Trace
from .design import finite
from .measurements import (
    _require_physical,
    metal,  # noqa: F401 - preserve geometry.metal for scripts
)


@dataclass(frozen=True)
class Feature:
    kind: str
    name: str
    net: str
    layers: tuple[int, ...]
    geometry: object


def stroke(trace: Trace):
    finite(trace.width, *trace.a, *trace.b)
    if (
        trace.width <= 0
        or type(trace.layer) is not int
        or trace.layer <= 0
        or trace.a == trace.b
    ):
        raise ValueError("Invalid trace")
    return LineString((trace.a, trace.b)).buffer(trace.width / 2, quad_segs=32)


def features(board: CopperBoard):
    """Enumerate physical copper, drill and mask envelopes separately, in board mm."""
    _require_physical(board)
    yield from _primitives(board, board.layers)
    for i, (net, layer, g) in enumerate(board.zones):
        yield Feature(
            "pour",
            board.pour_ids[i] if board.pour_ids else f"pour:{i}",
            net,
            (layer,),
            g,
        )


def _primitives(board, layers):
    for p in board.pads:
        name = f"{p.ref}.{p.pin}"
        if not p.hole.is_empty:
            yield Feature("hole", name, p.net, layers, p.hole)
        if p.hole.is_empty or p.plated:
            if p.layer_shapes:
                for layer in p.layers:
                    yield Feature("pad", name, p.net, (layer,), p.land(layer))
            else:
                yield Feature("pad", name, p.net, p.layers, p.copper)
            if not p.opening.is_empty:
                yield Feature(
                    "opening",
                    name,
                    p.net,
                    tuple(l for l in p.layers if l in (1, 2)),
                    p.opening,
                )
    for i, t in enumerate(board.traces):
        yield Feature(
            "track", t.primitive_id or f"track:{i}", t.net, (t.layer,), stroke(t)
        )
    yield from _via_features(board.vias, layers)


def _via_features(vias, layers):
    for i, v in enumerate(vias):
        name = v.primitive_id or f"via:{i}"
        yield Feature(
            "via",
            name,
            v.net,
            tuple(l for l in layers if l not in v.unused),
            Point(v.at).buffer(v.diameter / 2, quad_segs=32),
        )
        yield Feature(
            "hole",
            name,
            v.net,
            layers,
            Point(v.at).buffer(v.drill / 2, quad_segs=32),
        )


def plan_features(design):
    """Unclipped, unfilled envelopes, including pads parked outside the board."""
    yield from _primitives(CopperBoard.plan_geometry(design), design.layers)


class FeatureIndex:
    """Snapshot of geometry in mm. Rebuild it after changing a candidate."""

    def __init__(self, items, layers, evidence):
        self.evidence = evidence
        self.layers = tuple(layers)
        self._items = tuple(items)
        for item in self._items:
            if (
                item.geometry.is_empty
                or not item.geometry.is_valid
                or not set(item.layers) <= set(self.layers)
            ):
                raise ValueError(f"Invalid geometry or layer for {item.name}")
        self._tree = STRtree([f.geometry for f in self._items])

    @classmethod
    def from_design(cls, design):
        """Index planned pads, openings, tracks, drills and vias, without pours."""
        return cls(plan_features(design), design.layers, "plan")

    @classmethod
    def from_board(cls, board: CopperBoard):
        """Index feature envelopes including physical pours. Holes are separate."""
        return cls(features(board), board.layers, board.evidence)

    def query(self, region, layer: int, *, clearance: float = 0) -> list[Feature]:
        """Return envelopes within clearance, inclusive, in source feature order."""
        if (
            type(layer) is not int
            or layer not in self.layers
            or type(clearance) not in (float, int)
            or not math.isfinite(clearance)
            or clearance < 0
            or region.is_empty
            or not region.is_valid
        ):
            raise ValueError("Invalid search region, layer or clearance")
        hits = self._tree.query(region, predicate="dwithin", distance=clearance)
        return [self._items[i] for i in sorted(hits) if layer in self._items[i].layers]


def conflicts(items, region, layer, *, clearance=0):
    """Query caller-selected features against an arbitrary envelope, including contact."""
    finite(clearance)
    if (
        clearance < 0
        or type(layer) is not int
        or layer <= 0
        or region.is_empty
        or not region.is_valid
    ):
        raise ValueError("Invalid search region")
    result = []
    for item in items:
        if layer not in item.layers:
            continue
        g = item.geometry
        if g.is_empty or not g.is_valid:
            raise ValueError(f"Invalid geometry {item.name}")
        gap = region.distance(g)
        if gap > clearance:
            continue
        intersection = region.intersection(g)
        a, b = nearest_points(region, g)
        result.append(
            {
                "kind": item.kind,
                "name": item.name,
                "net": item.net,
                "layer": layer,
                "distance": gap,
                "region_xy": a.coords[0],
                "feature_xy": b.coords[0],
                "area": intersection.area,
            }
        )
    return result


def npth_conflicts(design, minimum_mm: float):
    """Locate planned pad, via and track envelopes too close to unplated drills.

    Uses one caller-supplied rule across all layers. Reports contact even at
    zero. Recheck physical fills, plated drills and drill-to-drill rules separately.
    """
    if (
        type(minimum_mm) not in (int, float)
        or not math.isfinite(minimum_mm)
        or minimum_mm < 0
    ):
        raise ValueError("Invalid NPTH clearance")
    board = CopperBoard.plan_geometry(design)
    copper = (
        f
        for f in _primitives(board, design.layers)
        if f.kind in {"track", "via", "pad"}
    )
    index = FeatureIndex(copper, design.layers, "plan")
    result = []
    for pad in board.pads:
        if pad.plated or pad.hole.is_empty:
            continue
        for layer in design.layers:
            nearby = index.query(pad.hole, layer, clearance=minimum_mm)
            for hit in conflicts(nearby, pad.hole, layer, clearance=minimum_mm):
                if hit["distance"] == 0 or hit["distance"] < minimum_mm:
                    result.append(dict(hit, ref=pad.ref, local_id=pad.local_id))
    return result


def edge_conflicts(items, edge, *, clearance=0):
    """Check full envelopes against a board polygon including internal cutouts.

    Geometry on the boundary is legal only at zero required clearance.
    Select the features the rule applies to before calling this function.
    """
    if (
        type(clearance) not in (float, int)
        or not math.isfinite(clearance)
        or clearance < 0
        or edge.is_empty
        or not edge.is_valid
        or edge.geom_type not in ("Polygon", "MultiPolygon")
    ):
        raise ValueError("Invalid board outline or clearance")
    boundary = edge.boundary
    result = []
    for item in items:
        g = item.geometry
        if g.is_empty or not g.is_valid:
            raise ValueError(f"Invalid geometry {item.name}")
        inside = edge.covers(g)
        if inside and not clearance:
            continue
        gap = g.distance(boundary) if inside else 0.0
        if inside and gap >= clearance:
            continue
        outside = g.difference(edge)
        p = (
            outside.representative_point()
            if not inside
            else nearest_points(g, boundary)[0]
        )
        result.append(
            {
                "name": item.name,
                "kind": item.kind,
                "net": item.net,
                "layers": item.layers,
                "distance_mm": gap,
                "outside_mm2": outside.area,
                "xy": p.coords[0],
            }
        )
    return result


def envelope(traces, *, margin=0):
    """Per-layer sweep including end caps. Margin expands the outside of each track."""
    finite(margin)
    if margin < 0:
        raise ValueError("Negative margin")
    groups = defaultdict(list)
    for t in traces:
        copper = stroke(t)
        groups[t.layer].append(
            copper.buffer(margin, quad_segs=32) if margin else copper
        )
    if not groups:
        raise ValueError("No traces selected")
    return {layer: union_all(polygons) for layer, polygons in groups.items()}


def reference_coverage(board, traces, reference, *, reference_layers=None):
    """Measure uncovered full width and centerline against explicit reference metal."""
    return _coverage(board, list(traces), reference, reference_layers, details=False)


def reference_details(board, traces, reference, *, reference_layers=None):
    """Locate gaps in the swept signal width above drilled reference metal.

    Coverage is a geometric projection. It cannot establish low return impedance
    or connectivity between islands. Missing metal, including a missing net,
    leaves the entire region uncovered. Unknown layer assignments are rejected.
    """
    return _coverage(board, list(traces), reference, reference_layers, details=True)


def _coverage(board, traces, reference, reference_layers, *, details, conductors=None):
    _require_physical(board)
    if not reference or any(t.net == reference for t in traces):
        raise ValueError("Expected a distinct reference net")
    if reference_layers is None:
        if len(board.layers) != 2:
            raise ValueError("Specify reference layer for each signal layer")
        targets = {1: 2, 2: 1}
    else:
        targets = reference_layers
    shapes = envelope(traces)
    for layer in shapes:
        if layer not in board.layers:
            raise ValueError(f"Unknown signal layer {layer}")
        target = targets.get(layer)
        if target not in board.layers or target == layer:
            raise ValueError(f"Invalid reference for layer {layer}")
    pieces = {targets[layer]: [] for layer in shapes}
    if conductors is None:
        conductors = board.conductors()
    for net, layer, geom, name, _ in conductors:
        if net == reference and layer in pieces:
            pieces[layer].append((name, geom))
    refs = {
        target: union_all([g for _, g in conductors])
        for target, conductors in pieces.items()
    }
    results = {}
    for layer, shape in shapes.items():
        target = targets[layer]
        ref = refs[target]
        missed = shape.difference(ref)
        center = union_all([LineString((t.a, t.b)) for t in traces if t.layer == layer])
        results[layer] = {
            "reference_layer": target,
            "area": shape.area,
            "missing_area": missed.area,
            "length": center.length,
            "missing_length": center.difference(ref).length,
            "missing": missed,
        }
        if details:
            gaps = []
            selected = [
                (t.primitive_id or f"track:{i}", stroke(t))
                for i, t in enumerate(traces)
                if t.layer == layer
            ]
            for part in get_parts(missed):
                if not part.area:
                    continue
                gaps.append(
                    {
                        "bounds": part.bounds,
                        "xy": part.representative_point().coords[0],
                        "area": part.area,
                        "trace_ids": tuple(
                            name
                            for name, geom in selected
                            if geom.intersection(part).area > 0
                        ),
                    }
                )
            results[layer].update(
                reference=reference,
                reference_ids=tuple(
                    dict.fromkeys(
                        name for name, g in pieces[target] if shape.intersects(g)
                    )
                ),
                evidence=board.evidence,
                source="caller" if reference_layers is not None else "opposite_layer",
                status="no_reference_metal"
                if ref.is_empty
                else "gap"
                if gaps
                else "covered",
                gaps=gaps,
            )
    return results


def reference_obstacles(board: CopperBoard, details):
    """Locate features overlapping the gaps returned by reference_details.

    Supply details from the same board. Empty overlap does not imply coverage:
    a void may be caused by clearances, the outline or an absent plane.
    """
    index = FeatureIndex.from_board(board)
    result = {}
    for layer, coverage in details.items():
        gap = coverage["missing"]
        target = coverage["reference_layer"]
        hits = result[layer] = []
        if gap.is_empty:
            continue
        items = [
            item
            for item in index.query(gap, target)
            if item.kind == "hole"
            or (item.kind != "opening" and item.net != coverage["reference"])
        ]
        hits.extend(row for row in conflicts(items, gap, target) if row["area"] > 0)
    return result


def path_traces(board, path):
    """Recover physical segments from trace_path, including partially traversed tracks.

    Exclude via barrels and virtual pad-center links. Reject ambiguous overlapping widths.
    """
    _require_physical(board)
    if not path:
        raise ValueError("Missing trace path")
    nodes = path["nodes"]
    start = nodes[0][2]
    (pad,) = [p for p in board.pads if p.ref + "." + p.pin == start]
    result = []
    for a, b in pairwise(nodes[1:-1]):
        if a[2] != b[2]:
            if a[:2] != b[:2]:
                raise ValueError("Nonvertical layer change")
            continue
        points = Point(a[:2]), Point(b[:2])
        matches = [
            t
            for t in board.traces
            if t.net == pad.net
            and t.layer == a[2]
            and all(LineString((t.a, t.b)).distance(q) < 2e-6 for q in points)
        ]
        if len({t.width for t in matches}) != 1:
            raise ValueError("Missing or ambiguous conductor width")
        result.append(
            Trace(
                pad.net,
                a[2],
                matches[0].width,
                tuple(a[:2]),
                tuple(b[:2]),
                matches[0].primitive_id if len(matches) == 1 else None,
            )
        )
    return result


def parallel_sections(first, second, *, tolerance=1e-5):
    """Yield same-layer parallel intervals and signed edge clearance in mm."""
    finite(tolerance)
    if tolerance < 0:
        raise ValueError("Negative tolerance")
    second = list(second)
    for t in first:
        x, y = t.a
        length = math.dist(t.a, t.b)
        ux, uy = (t.b[0] - x) / length, (t.b[1] - y) / length
        for u in second:
            if u.layer != t.layer:
                continue
            offsets = [(i - x) * uy - (j - y) * ux for i, j in (u.a, u.b)]
            if abs(offsets[0] - offsets[1]) > tolerance:
                continue
            start, end = sorted((i - x) * ux + (j - y) * uy for i, j in (u.a, u.b))
            lo, hi = max(start, 0), min(end, length)
            if hi <= lo:
                continue
            yield {
                "layer": t.layer,
                "first": t.primitive_id,
                "second": u.primitive_id,
                "a": (x + ux * lo, y + uy * lo),
                "b": (x + ux * hi, y + uy * hi),
                "length": hi - lo,
                "gap": abs(offsets[0]) - (t.width + u.width) / 2,
            }


# Match the six-decimal mm coordinates used for trace path nodes.
_JUNCTION_TOLERANCE = 1e-6


def _contacts(rows):
    lines = [LineString((r["a"], r["b"])) for r in rows]
    tree = STRtree(lines)
    for i, line in enumerate(lines):
        hits = tree.query(line, predicate="dwithin", distance=_JUNCTION_TOLERANCE)
        for j in sorted(hits):
            if j <= i:
                continue
            other = lines[j]
            contact = line.intersection(other)
            # Native mil conversion can leave a branch just short of its trunk.
            if contact.is_empty:
                contact = nearest_points(line, other)[0]
            for point in contact.coords:
                yield rows[i], rows[j], point


def _junctions(segments):
    """Collect outgoing rays at same-net contacts without splitting source records."""
    groups = defaultdict(list)
    for row in segments:
        groups[row["net"], row["layer"]].append(row)
    for (net, layer), rows in groups.items():
        if len(rows) < 2:
            continue
        joints = defaultdict(dict)
        for first, second, point in _contacts(rows):
            rays = joints[tuple(round(v, 6) for v in point)]
            # Each passing trace contributes two rays. Count each just once even
            # when multiple arms meet at the same point.
            for row in (first, second):
                a, b = row["a"], row["b"]
                heading = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
                if math.dist(a, point) > _JUNCTION_TOLERANCE:
                    rays[row["index"], "a"] = heading + 180
                if math.dist(b, point) > _JUNCTION_TOLERANCE:
                    rays[row["index"], "b"] = heading
        for xy, rays in joints.items():
            for ((i, _), a), ((j, _), b) in combinations(rays.items(), 2):
                if i == j:
                    continue
                yield {
                    "net": net,
                    "layer": layer,
                    "xy": xy,
                    "tracks": (i, j),
                    "primitive_ids": (
                        segments[i]["primitive_id"],
                        segments[j]["primitive_id"],
                    ),
                    "degree": len(rays),
                    "angle": abs(math.remainder(a - b, 360)),
                }


def track_details(traces, *, shorter_than):
    """Segment bearings, short links and angles at endpoints, branches and crossings."""
    finite(shorter_than)
    if shorter_than < 0:
        raise ValueError("Negative threshold")
    segments = []
    for i, t in enumerate(traces):
        length = math.dist(t.a, t.b)
        if not length:
            raise ValueError("Empty segment")
        angle = math.degrees(math.atan2(t.b[1] - t.a[1], t.b[0] - t.a[0]))
        segments.append(
            {
                "index": i,
                "primitive_id": t.primitive_id,
                "net": t.net,
                "layer": t.layer,
                "a": t.a,
                "b": t.b,
                "length": length,
                "bearing": angle % 180,
                "width": t.width,
                "short": length < shorter_than,
            }
        )
    return {"segments": segments, "junctions": list(_junctions(segments))}


def courtyard(design, ref: str, layer: int) -> Feature:
    """Transform a single closed footprint POLY on a caller-selected courtyard layer.

    The returned envelope uses the component's assembly side and the centreline
    of the contour, without line width. Never infer missing or segmented outlines.
    """
    from shapely import Polygon

    from .design import _world_transform, path_points
    from .fab.paths import Pose

    if ref not in design.parts or type(layer) is not int or layer <= 0:
        raise ValueError("Unknown footprint or invalid layer")
    _, body, doc = design.parts[ref]
    rows = [(h, b) for h, b in doc if b.get("layerId") == layer]
    if len(rows) != 1 or rows[0][0]["type"] != "POLY":
        raise ValueError(f"Expected a single courtyard contour for {ref}")
    points = path_points(rows[0][1]["path"])
    if len(points) < 4 or points[0] != points[-1]:
        raise ValueError(f"Open courtyard for {ref}")
    shape = Polygon(points)
    if not shape.is_valid or not shape.area:
        raise ValueError(f"Invalid courtyard for {ref}")
    side = body["layerId"]
    pose = Pose(*design.pose(ref), side == 2)
    return Feature("courtyard", ref, "", (side,), _world_transform(pose)(shape))
