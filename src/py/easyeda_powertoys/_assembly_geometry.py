"""Evaluate mechanical envelopes and local solder connections in board millimetres."""

from collections import defaultdict
from itertools import pairwise
from math import atan2, ceil, cos, degrees, isfinite, pi, radians, sin, sqrt

from shapely import LineString, Point, Polygon, STRtree, get_parts, union_all
from shapely.affinity import rotate, scale, translate
from shapely.ops import linemerge

from ._assessment import assessment, dimension, pad_id, witnesses
from ._routes import Connections


def _xy(point):
    if (
        not isinstance(point, (tuple, list))
        or len(point) != 2
        or not all(type(x) in (float, int) and isfinite(x) for x in point)
    ):
        raise ValueError("Expected finite XY coordinates")
    return point


def transform(shape, layer, angle, center):
    """Local drawing to board space, bottom reflected about X before Y-down rotation."""
    if layer not in (1, 2):
        raise ValueError("Expected an outer face")
    _xy(center)
    if type(angle) not in (int, float) or not isfinite(angle):
        raise ValueError("Invalid drawing angle")
    if layer == 2:
        shape = scale(shape, 1, -1, origin=(0, 0))
    return translate(rotate(shape, -angle, origin=(0, 0)), *center)


def _rotating_hex(points, radius, lo, hi):
    """Sweep each corner and join adjacent arcs at the two limiting flats."""
    span = radians(hi - lo)
    sweep = pi / 3
    n = ceil(hi - lo)
    step = span / n
    # Bound each arc from outside by tangents at most one degree apart.
    tangent = radius / cos(step / 2)
    meeting = radius * cos(sweep / 2) / cos(span / 2)
    outline = []
    for i in range(6):
        angle = radians(lo) + i * sweep
        outline.append((radius * cos(angle), radius * sin(angle)))
        for j in range(n):
            t = angle + (j + 0.5) * step
            outline.append((tangent * cos(t), tangent * sin(t)))
        outline.append((radius * cos(angle + span), radius * sin(angle + span)))
        t = angle + (span + sweep) / 2
        outline.append((meeting * cos(t), meeting * sin(t)))
    if len(points) == 1:
        return translate(Polygon(outline), *points[0])
    # Translate the triangular sectors separately to retain concave flat junctions.
    return union_all(
        [
            union_all(
                [Point(x + dx, y + dy) for x, y in points for dx, dy in ((0, 0), a, b)]
            ).convex_hull
            for a, b in pairwise(outline + outline[:1])
        ]
    )


def _hardware(spec, hole):
    center = hole.centroid
    offset = _xy(spec.get("offset", (0, 0)))
    x, y = center.x + offset[0], center.y + offset[1]
    tolerance = dimension(spec.get("tolerance", 0))
    travel = spec.get("travel", [(0, 0)])
    points = [(x + a, y + b) for a, b in map(_xy, travel)]
    if not points or ("across_flats" in spec and "diameter" in spec):
        raise ValueError("Missing travel or conflicting contact shapes")
    if "across_flats" in spec:
        radius = dimension(spec["across_flats"], positive=True) / sqrt(3)
        angle = spec.get("rotation")
    else:
        radius = dimension(spec["diameter"], positive=True) / 2
        angle = None
    if isinstance(angle, (tuple, list)):
        lo, hi = angle
        if not (isfinite(lo) and isfinite(hi) and hi >= lo):
            raise ValueError("Invalid rotation range")
        if hi == lo:
            angle = lo
        elif hi - lo >= 60:
            angle = None
    if isinstance(angle, (tuple, list)):
        shape = _rotating_hex(points, radius, *angle).buffer(tolerance)
    elif angle is None:
        shape = union_all([Point(p) for p in points]).convex_hull.buffer(
            (radius + tolerance) / cos(pi / 512), quad_segs=128
        )
    else:
        if type(angle) not in (int, float) or not isfinite(angle):
            raise ValueError("Invalid rotation")
        theta = radians(angle)
        shape = union_all(
            [
                Polygon(
                    [
                        (
                            u + radius * cos(theta + i * pi / 3),
                            v + radius * sin(theta + i * pi / 3),
                        )
                        for i in range(6)
                    ]
                )
                for u, v in points
            ]
        ).convex_hull.buffer(tolerance)
    void = dimension(spec.get("inner_diameter", 0)) / 2
    if void >= radius:
        raise ValueError("Invalid washer")
    if void > tolerance:
        guaranteed = Point(points[0]).buffer(void - tolerance)
        for p in points[1:]:
            guaranteed = guaranteed.intersection(Point(p).buffer(void - tolerance))
        shape = shape.difference(guaranteed)
    return shape, radius


def mounting_clearance(board, hardware=None, *, masks=None):
    """Measure cutout rims or worst contact over translated fastener outlines."""
    holes = defaultdict(list)
    for i, ring in enumerate(board.edge.interiors):
        holes[f"cutout:{i}"].append(Polygon(ring))
    for p in board.pads:
        if not p.hole.is_empty:
            holes[pad_id(p)].append(p.hole)
    if hardware is None:
        hardware = [
            {"hole": name, "layer": layer} for name in sorted(holes) for layer in (1, 2)
        ]
    faces = {1: [], 2: []}
    for net, layer, shape, name, kind in board.conductors():
        if layer in faces:
            faces[layer].append((net, name, shape))
    trees = {layer: STRtree([m[2] for m in parts]) for layer, parts in faces.items()}
    rows, missing, omitted = [], [], []
    for spec in hardware:
        layer, name = spec["layer"], spec["hole"]
        base = {
            "check": "mount",
            "layer": layer,
            "hole": name,
            "section": spec.get("section"),
        }
        if spec.get("height") is not None:
            base["height_mm"] = dimension(spec["height"])
        if spec.get("fit") == "dnp":
            omitted.append(dict(base, reason="dnp"))
            continue
        if len(holes[name]) != 1 or layer not in (1, 2):
            missing.append(
                dict(base, reason="unknown hole, ambiguous hole or wrong face")
            )
            continue
        hole = holes[name][0]
        nominal = "diameter" not in spec and "across_flats" not in spec
        shape, radius = (hole, None) if nominal else _hardware(spec, hole)
        clearance = dimension(spec.get("minimum", 0))
        mask = (masks or {}).get(layer)
        candidates = []
        tree = trees[layer]
        nearest = tree.nearest(shape)
        if nearest is None:
            missing.append(dict(base, reason="no face copper"))
            continue
        search = max(clearance, shape.distance(faces[layer][nearest][2])) + 1e-10
        for i in tree.query(shape, predicate="dwithin", distance=search):
            net, source, copper = faces[layer][i]
            gap = shape.distance(copper)
            overlap = shape.intersection(copper)
            conflict = gap < clearance or not overlap.is_empty
            allowed = net in spec.get("allowed", ())
            exposed = None if mask is None else overlap.intersection(mask).area > 0
            status = "measured"
            if not nominal and conflict and not allowed:
                status = (
                    "failed"
                    if exposed
                    else "unresolved"
                    if exposed is None
                    else "review"
                )
            candidates.append(
                dict(
                    base,
                    status=status,
                    objects=[name, source],
                    net=net,
                    allowed=allowed,
                    exposed=exposed,
                    radius_mm=radius,
                    overlap_mm2=overlap.area,
                    clearance_mm=gap,
                    minimum=clearance,
                    points=witnesses(shape, copper),
                    nominal=nominal,
                )
            )
        if not candidates:
            missing.append(dict(base, reason="no face copper"))
            continue
        minimum = min(r["clearance_mm"] for r in candidates)
        rows.extend(
            r
            for r in candidates
            if r["clearance_mm"] <= max(minimum, clearance) + 1e-10
        )
        if not nominal and spec.get("height") is None:
            missing.append(dict(base, reason="height clearance not supplied"))
        if not nominal and mask is None:
            missing.append(dict(base, reason="mask exposure unknown"))
    return assessment(
        board.evidence, hardware, rows, unresolved=missing, excluded=omitted
    )


def body_clearance(bodies, edges, *, minimum, exceptions=()):
    """Measure fitted outlines against every named edge and retain tangent ties."""
    dimension(minimum)
    rows, unknown, excluded = [], [], []
    indexes = {}
    for key, line in sorted(edges.items()):
        segments = [
            LineString([a, b]) for a, b in pairwise(LineString(line).coords) if a != b
        ]
        indexes[key] = STRtree(segments)
    for body in bodies:
        ref, layer = body["ref"], body["layer"]
        base = {
            "check": "body",
            "objects": [ref],
            "layer": layer,
            "source": body.get("source"),
        }
        if body.get("fit") == "dnp":
            excluded.append(dict(base, reason="dnp"))
            continue
        shape = body.get("shape")
        if (
            layer not in (1, 2)
            or shape is None
            or shape.is_empty
            or not shape.is_valid
            or not shape.area
            or not edges
        ):
            unknown.append(dict(base, reason="missing outline or edge"))
            continue
        axis = body.get("axis")
        if axis is not None:
            _xy(axis)
        if "center" in body:
            shape = transform(shape, layer, body["angle"], body["center"])
            if axis:
                axis = transform(Point(axis), layer, body["angle"], (0, 0)).coords[0]
        if (
            not base["source"]
            or body.get("estimate")
            or body.get("outline") in ("courtyard", "footprint")
            or not body.get("kind")
        ):
            unknown.append(dict(base, reason="estimated body or missing part data"))
        for key, tree in indexes.items():
            if not len(tree):
                unknown.append(dict(base, edge=key, reason="missing section"))
                continue
            gap = tree.geometries[tree.nearest(shape)].distance(shape)
            for index in sorted(
                tree.query(shape, predicate="dwithin", distance=gap + 1e-9)
            ):
                s = tree.geometries[index]
                angle = None
                if body.get("kind") == "MLCC":
                    if axis and any(axis):
                        (x, y), (u, v) = s.coords
                        delta = (
                            degrees(atan2(v - y, u - x) - atan2(axis[1], axis[0])) % 180
                        )
                        angle = min(delta, 180 - delta)
                    else:
                        unknown.append(
                            dict(base, edge=key, reason="ambiguous ceramic axis")
                        )
                reason = next(
                    (
                        e["reason"]
                        for e in exceptions
                        if (e["ref"], e["layer"], e["edge"]) == (ref, layer, key)
                        and isinstance(e.get("reason"), str)
                        and e["reason"].strip()
                    ),
                    None,
                )
                row = dict(
                    base,
                    edge=key,
                    points=witnesses(shape, s),
                    angle_deg=angle,
                    clearance_mm=gap,
                    minimum=minimum,
                    overhang=s.relate_pattern(shape, "1********"),
                    status="failed" if gap < minimum - 1e-10 else "measured",
                )
                if reason:
                    excluded.append(dict(row, reason=reason))
                else:
                    rows.append(row)
    return assessment(
        "supplied drawings",
        [b["ref"] for b in bodies],
        rows,
        unresolved=unknown,
        excluded=excluded,
    )


def _relief(land, pour, gap):
    inner, outer = land, land.buffer(0.85 * gap)
    if pour.covers(outer.difference(inner)):
        return "solid", 0, None, []
    pieces = [
        g
        for g in get_parts(pour.intersection(outer.difference(inner)))
        if g.area and g.distance(inner) < 1e-8 and g.distance(outer.boundary) < 1e-8
    ]
    if not pieces:
        return "isolated", 0, None, []
    widths = []
    clear = []
    for ratio in (0.25, 0.5, 0.75):
        ring = land.buffer(ratio * gap).boundary
        crossing = ring.intersection(union_all(pieces))
        if crossing.geom_type == "MultiLineString":
            crossing = linemerge(crossing)
        cuts = [s.length for s in get_parts(crossing) if s.length > 1e-9]
        if len(cuts) != len(pieces):
            return "ambiguous", None, None, []
        widths.extend(cuts)
        clear.append(ring.length - sum(cuts))
    return "relieved", len(pieces), min(widths), clear


def pad_connections(board, requests, *, window, pairs=()):
    """Measure actual thermal attachments and paired copper in equal-radius windows."""
    dimension(window, positive=True)
    conn = Connections(board)
    rows, unknown, excluded = [], [], []
    areas = {}
    omitted = set()
    widths = {
        t.primitive_id or f"track:{i}": t.width for i, t in enumerate(board.traces)
    }
    for spec in requests:
        key, layer = spec["pad"], spec["layer"]
        base = {"check": "thermal", "layer": layer, "objects": [key]}
        if spec.get("fit") == "dnp":
            omitted.add((key, layer))
            excluded.append(dict(base, reason="dnp"))
            continue
        try:
            pad = conn.pad(key)
            group = conn.component(key)
            if layer not in pad.layers:
                raise ValueError("No retained land on layer")
        except ValueError as error:
            unknown.append(dict(base, reason=str(error)))
            continue
        defaults = [
            d for d in spec.get("defaults", ()) if d.get("layer", layer) == layer
        ]
        order = {"zone": 0, "plane": 0, "layer": 1, "pad": 2}
        settings = {}
        for field in ("gap", "spokes", "width", "attachment"):
            choices = [d for d in defaults if field in d]
            if spec.get(field) is not None:
                settings[field] = spec[field]
            elif choices:
                top = max(order[d["scope"]] for d in choices)
                values = {d[field] for d in choices if order[d["scope"]] == top}
                if len(values) != 1:
                    unknown.append(dict(base, reason=f"conflicting {field} settings"))
                else:
                    settings[field] = values.pop()
        if "gap" not in settings:
            unknown.append(dict(base, reason="missing thermal contour gap"))
            continue
        gap = dimension(settings["gap"], positive=True)
        land = pad.land(layer)
        nearby = Point(pad.center).buffer(window, quad_segs=64)
        parts = defaultdict(list)
        planes = set()
        for i in conn.by_group[group]:
            _, side, g, name, kind = conn.items[i]
            if kind == "pour" and g.intersects(nearby):
                planes.add(side)
            if layer == side and g.intersects(nearby):
                parts[kind].append((name, g))
        copper = union_all([g for records in parts.values() for _, g in records])
        area = copper.intersection(nearby).difference(land).area
        areas[key, layer] = area
        pour = union_all([g for _, g in parts["pour"]])
        kind, n, width, clear = _relief(land, pour, gap)
        expected = settings.get("spokes")
        minimum_width = settings.get("width")
        if minimum_width is not None:
            dimension(minimum_width, positive=True)
        if expected is not None and (type(expected) is not int or expected < 0):
            raise ValueError("Invalid spoke count")
        status = "unresolved" if kind == "ambiguous" else "measured"
        if n is not None and (
            (expected is not None and n != expected)
            or (settings.get("attachment") and settings["attachment"] != kind)
            or (
                minimum_width is not None
                and width is not None
                and width < minimum_width - 1e-9
            )
        ):
            status = "failed"
        rows.append(
            dict(
                base,
                attachment=kind,
                spokes=n,
                width_mm=width,
                clear_mm=clear,
                status=status,
                area_mm2=area,
                window_mm=window,
                expected=expected,
                settings=settings,
                planes=sorted(planes),
                vias=len({name for name, _ in parts["via"]}),
                tracks=sorted({(name, widths[name]) for name, _ in parts["track"]}),
                pours=sorted({name for name, _ in parts["pour"]}),
            )
        )
    for a, b, layer in pairs:
        if (a, layer) in omitted or (b, layer) in omitted:
            excluded.append(
                {
                    "check": "imbalance",
                    "layer": layer,
                    "objects": [a, b],
                    "reason": "dnp",
                }
            )
            continue
        x, y = areas.get((a, layer)), areas.get((b, layer))
        ratio = None if x is None or y is None or x + y <= 0 else abs(x - y) / (x + y)
        rows.append(
            {
                "check": "imbalance",
                "layer": layer,
                "objects": [a, b],
                "areas_mm2": [x, y],
                "ratio": ratio,
                "status": "unresolved"
                if ratio is None
                else "review"
                if ratio
                else "measured",
            }
        )
    return assessment(
        board.evidence, requests, rows, unresolved=unknown, excluded=excluded
    )
