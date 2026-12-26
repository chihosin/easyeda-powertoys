"""Measure ordered pre-drill images using externally selected manufacturing rules."""

from collections import defaultdict
from itertools import pairwise
from math import atan2, degrees, dist, hypot

from shapely import LineString, Point, STRtree, get_parts, union_all
from shapely.ops import nearest_points

from ._assessment import assessment, digest, dimension, pad_id, witnesses
from .geometry import FeatureIndex


def _boundaries(image):
    for shape in get_parts(image):
        for ring in (shape.exterior, *shape.interiors):
            yield from ((a, b) for a, b in pairwise(ring.coords) if a != b)


def _sections(image, limit, solid):
    # Collinear vertices from distinct flashes describe a single physical section.
    edges = list(_boundaries(image.simplify(0)))
    lines = [LineString(edge) for edge in edges]
    tree = STRtree(lines)

    adjacent = defaultdict(list)
    for k, (u, v) in enumerate(edges):
        adjacent[u].append(k)
        adjacent[v].append(k)

    def parallel_at(point, opposite):
        # A long flat already contributes its midpoint. Skip coincident end samples.
        for k in adjacent.get(point.coords[0], ()):
            a, b = edges[k]
            if (
                abs(
                    (a[0] - b[0]) * (point.x - opposite.x)
                    + (a[1] - b[1]) * (point.y - opposite.y)
                )
                < 1e-12
            ):
                return True
        return False

    seen = set()
    for i, (a, b) in enumerate(edges):
        length = dist(a, b)
        dx, dy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        for j in tree.query(lines[i], predicate="dwithin", distance=limit):
            if j <= i:
                continue
            c, d = edges[j]
            if a in (c, d) or b in (c, d):
                continue
            projection = (d[0] - c[0]) * dx + (d[1] - c[1]) * dy
            if abs(projection) < 0.95 * dist(c, d):
                continue
            left = (c[0] - a[0]) * dx + (c[1] - a[1]) * dy
            lo, hi = sorted((left, left + projection))
            lo, hi = max(0, lo), min(length, hi)
            if hi - lo > 1e-10 and abs(abs(projection) - dist(c, d)) < 1e-10:
                p = lines[i].interpolate((lo + hi) / 2)
                q = nearest_points(p, lines[j])[1]
            else:
                p, q = nearest_points(lines[i], lines[j])
            width = p.distance(q)
            if (
                width < 1e-9
                or width > limit + 1e-10
                or abs((p.x - q.x) * dx + (p.y - q.y) * dy) > 0.32 * width
            ):
                continue
            if any(
                lines[k].distance(opposite) < width - 1e-10
                for point, opposite in ((p, q), (q, p))
                for k in adjacent.get(point.coords[0], ())
            ):
                continue
            if parallel_at(p, q) and parallel_at(q, p):
                continue
            section = LineString([p, q])
            key = tuple(sorted((round(x, 8), round(y, 8)) for x, y in section.coords))
            if key in seen:
                continue
            inner = LineString(
                [section.interpolate(s, normalized=True) for s in (0.00001, 0.99999)]
            )
            inside = image.covers(inner) if solid else image.disjoint(inner)
            if inside:
                seen.add(key)
                yield {
                    "actual": width,
                    "points": tuple(section.coords),
                    "extent_mm": max(0, hi - lo),
                }


def _tips(image, limit):
    for piece in get_parts(image):
        ring = list(piece.exterior.coords)[:-1]
        for i, b in enumerate(ring):
            a, c = ring[i - 1], ring[(i + 1) % len(ring)]
            x, y = a[0] - b[0], a[1] - b[1]
            u, v = c[0] - b[0], c[1] - b[1]
            angle = abs(degrees(atan2(x * v - y * u, x * u + y * v)))
            if angle < limit and (x * v - y * u < 0) == piece.exterior.is_ccw:
                yield {
                    "actual": angle,
                    "points": (b,),
                    "extent_mm": min(hypot(x, y), hypot(u, v)),
                }


def _near_pairs(shapes, limit):
    tree = STRtree(shapes)
    for i, g in enumerate(shapes):
        for j in tree.query(g, predicate="dwithin", distance=limit):
            if i < j:
                yield i, int(j)


def _attribution(index, layer, row):
    sides = []
    for point in row["points"]:
        matches = index.query(Point(point), layer, clearance=0.003)
        sides.append([f for f in matches if f.kind not in ("opening", "hole")])
    row["objects"] = [sorted({f.name for f in group}) for group in sides]
    row["nets"] = [sorted({f.net for f in group}) for group in sides]
    row["kinds"] = [sorted({f.kind for f in group}) for group in sides]
    if len(sides) == 2:
        row["relation"] = (
            ("same" if row["nets"][0] == row["nets"][1] else "different")
            if all(len(n) == 1 and n[0] for n in row["nets"])
            else "unknown"
        )


def _holes(index, layer, image, drills, rule, limit):
    check = rule["check"]
    sweeps = [d.sweep for d in drills]
    if check == "hole_gap":
        eligible = [
            i
            for i, d in enumerate(drills)
            if "plated" not in rule or d.plated == rule["plated"]
        ]
        if len(eligible) < 2:
            yield {"reason": "fewer than two applicable holes"}
        for left, right in _near_pairs([sweeps[i] for i in eligible], limit):
            i, j = sorted(
                (eligible[left], eligible[right]), key=lambda k: drills[k].source
            )
            yield {
                "objects": [drills[i].source, drills[j].source],
                "points": witnesses(sweeps[i], sweeps[j]),
                "actual": sweeps[i].distance(sweeps[j]),
            }
        return
    for hit, hole in zip(drills, sweeps, strict=True):
        if hit.plated != rule.get("plated", hit.plated):
            continue
        row = {
            "objects": [hit.source],
            "points": hit.ends,
            "plated": hit.plated,
            "tool_mm": hit.diameter,
        }
        if check == "slot_ratio":
            if len(hit.ends) == 2:
                total = dist(*hit.ends) + hit.diameter
                yield dict(row, actual=total / hit.diameter, overall_mm=total)
            continue
        if check == "tool":
            yield dict(row, actual=hit.diameter)
            continue
        if check == "finished":
            if "compensation_mm" not in rule:
                yield dict(row, reason="unknown finished diameter")
            elif dimension(rule["compensation_mm"]) >= hit.diameter:
                yield dict(row, reason="invalid finished diameter")
            else:
                yield dict(row, actual=hit.diameter - rule["compensation_mm"])
            continue
        nearby = index.query(hole, layer, clearance=limit + 0.003)
        lands = [
            f
            for f in nearby
            if f.kind in ("via", "pad") and f.geometry.covers(hole.centroid)
        ]
        if len(lands) > 1:
            yield dict(row, reason="ambiguous land")
            continue
        if check == "ring":
            if not hit.plated:
                continue
            if (
                layer not in (1, 2)
                and not lands
                and hit.source in rule.get("unused", ())
            ):
                yield dict(row, reason="unused inner land", status="excluded")
                continue
            retained = lands[0].geometry.intersection(image) if lands else None
            value = (
                hole.distance(retained.boundary)
                if retained and retained.covers(hole)
                else 0
            )
            if retained and not retained.boundary.is_empty:
                row["points"] = witnesses(hole.boundary, retained.boundary)
            yield dict(row, actual=value, land=lands[0].name if lands else None)
        elif check == "hole_copper":
            if hit.plated and not lands:
                yield dict(row, reason="unresolved plated land")
                continue
            allowed = [
                f.geometry
                for f in nearby
                if hit.plated
                and lands
                and f.net
                and f.net == lands[0].net
                and f.kind not in ("hole", "opening")
            ]
            foreign = image.intersection(hole.buffer(limit + 0.004)).difference(
                union_all(allowed)
            )
            if not foreign.is_empty:
                yield dict(
                    row, actual=hole.distance(foreign), points=witnesses(hole, foreign)
                )


def _measure(board, index, layer, images, drills, rule, limit, sections):
    check = rule["check"]
    image = images["copper"]
    if check in ("gap", "width"):
        for row in _sections(image, limit, check == "width"):
            _attribution(index, layer, row)
            if "relation" in rule and row["relation"] == "unknown":
                yield dict(row, reason="unidentified copper")
            elif "relation" in rule and rule["relation"] != row["relation"]:
                continue
            elif "pair" in rule and any(len(k) != 1 for k in row["kinds"]):
                yield dict(row, reason="unidentified object pair")
            elif "pair" not in rule or sorted(rule["pair"]) == sorted(
                k[0] for k in row["kinds"]
            ):
                yield row
    elif check == "angle":
        for row in _tips(image, limit):
            _attribution(index, layer, row)
            yield row
    elif check == "area":
        for part in get_parts(image):
            row = {
                "actual": part.area,
                "points": (part.representative_point().coords[0],),
                "bounds": part.bounds,
            }
            _attribution(index, layer, row)
            yield row
    elif check in ("ring", "hole_copper", "tool", "finished", "hole_gap", "slot_ratio"):
        yield from _holes(index, layer, image, drills, rule, limit)
    elif check == "edge":
        process = rule["process"]
        edges = sections.get(
            process, [board.edge.boundary] if process == "mill" else []
        )
        if not edges:
            yield {"reason": "missing panel section"}
        parts = get_parts(image)
        tree = STRtree(parts)
        outside_parts = {
            i
            for i, part in enumerate(parts)
            if process == "mill" and not board.edge.covers(part)
        }
        for number, edge in enumerate(edges):
            if (
                edge.geom_type not in ("LineString", "LinearRing", "MultiLineString")
                or edge.is_empty
                or not edge.is_valid
                or edge.length <= 0
            ):
                yield {"reason": "invalid panel section", "section": number}
                continue
            # Keep every marginal or failing section and the nearest passing control.
            nearby = set(tree.query(edge, predicate="dwithin", distance=limit))
            nearby.update(tree.query_nearest(edge))
            for i in sorted(nearby | outside_parts):
                part = parts[i]
                outside = i in outside_parts
                yield {
                    "actual": 0 if outside else part.distance(edge),
                    "outside": outside,
                    "section": number,
                    "points": witnesses(part, edge),
                }
    else:
        mask = images.get("mask")
        silk = images.get("silk")
        if (check != "legend_land" and mask is None) or (
            check.startswith("legend") and silk is None
        ):
            yield {"reason": "missing mask or legend"}
            return
        pads = [p for p in board.pads if layer in p.layers]
        if check == "legend_land":
            for p in pads:
                yield {
                    "objects": [pad_id(p)],
                    "actual": silk.distance(p.land(layer)),
                    "points": witnesses(silk, p.land(layer)),
                }
            return
        windows = list(get_parts(mask))
        pad_tree = STRtree([p.land(layer) for p in pads])
        mapped = [
            sorted(
                pad_id(pads[j])
                for j in pad_tree.query(g, predicate="intersects")
                if pads[j].land(layer).intersection(g).area > 0
            )
            for g in windows
        ]
        if check == "mask_dam":
            for i, j in _near_pairs(windows, limit):
                a, b = windows[i], windows[j]
                yield {
                    "actual": a.distance(b),
                    "points": witnesses(a, b),
                    "windows": [i, j],
                    "objects": sorted(mapped[i] + mapped[j]),
                }
        for i, g in enumerate(windows):
            ids = mapped[i]
            if check == "mask_dam" and len(ids) > 1:
                yield {
                    "actual": 0,
                    "objects": ids,
                    "shared": True,
                    "points": (g.representative_point().coords[0],),
                }
            elif check == "legend_mask":
                yield {
                    "actual": g.distance(silk),
                    "points": witnesses(g, silk),
                    "objects": ids,
                }
            elif check == "mask_track":
                for f in index.query(g, layer, clearance=limit):
                    if f.kind == "track" and f.geometry.intersects(image):
                        copper = f.geometry.intersection(image)
                        yield {
                            "actual": g.distance(copper),
                            "points": witnesses(g, copper),
                            "objects": [*ids, f.name],
                        }


_CHECKS = {
    "gap",
    "width",
    "angle",
    "area",
    "edge",
    "tool",
    "finished",
    "slot_ratio",
    "hole_gap",
    "ring",
    "hole_copper",
    "mask_dam",
    "mask_track",
    "legend_land",
    "legend_mask",
}


def inspect_layers(board, images, drills, profile, *, sections=None):
    """Check selected physical layers. Caller-supplied images have no archive binding."""
    evidence = {
        "board": board.evidence,
        "profile_sha256": digest(profile),
        "profile": profile.get("id"),
    }
    if (
        profile.get("units") != "mm"
        or not all(
            profile.get(k)
            for k in (
                "id",
                "vendor",
                "service",
                "source",
                "revision",
                "mask",
                "routing",
                "finish",
                "rules",
            )
        )
        or not profile["source"].startswith(("https://", "http://"))
    ):
        raise ValueError("Missing process identity, units or source")
    layers = {int(k): v for k, v in profile["layers"].items()}
    if (
        len(layers) != len(profile["layers"])
        or set(layers) != set(board.layers)
        or any(
            v["role"] != ("outer" if k in (1, 2) else "inner")
            or not dimension(v["oz"], positive=True)
            for k, v in layers.items()
        )
    ):
        raise ValueError("Unidentified process stack")
    index = FeatureIndex.from_board(board)
    rows, unknown, excluded = [], [], []
    rules = profile["rules"]
    exceptions = profile.get("exceptions", ())
    for item in exceptions:
        if (
            item.get("check") not in _CHECKS
            or item.get("layer") not in board.layers
            or not isinstance(item.get("objects"), list)
            or not item["objects"]
            or not all(item["objects"])
            or not isinstance(item.get("reason"), str)
            or not item["reason"].strip()
        ):
            raise ValueError("Invalid process exception")
    scopes = set()
    for rule in rules:
        check = rule["check"]
        layer = rule["layer"]
        limit = dimension(rule["minimum"], positive=True)
        error = dimension(rule.get("uncertainty", 0))
        base = {
            "check": check,
            "layer": layer,
            "rule": rule,
            "source": profile["source"],
            "revision": profile["revision"],
            "minimum": limit,
            "units": {"area": "mm2", "angle": "deg", "slot_ratio": "ratio"}.get(
                check, "mm"
            ),
        }
        allowed = {
            "gap": {"relation", "pair"},
            "width": {"relation", "pair"},
            "tool": {"plated"},
            "finished": {"plated", "compensation_mm"},
            "slot_ratio": {"plated"},
            "hole_gap": {"plated"},
            "hole_copper": {"plated"},
            "ring": {"plated", "unused"},
            "edge": {"process"},
        }
        if (
            check not in _CHECKS
            or type(layer) is not int
            or layer not in board.layers
            or layer not in images
            or not images[layer].get("copper")
            or set(rule)
            - {"layer", "check", "minimum", "uncertainty"}
            - allowed.get(check, set())
            or ("plated" in rule and type(rule["plated"]) is not bool)
            or ("relation" in rule and rule["relation"] not in ("same", "different"))
            or (
                "pair" in rule
                and (
                    not isinstance(rule["pair"], (list, tuple))
                    or len(rule["pair"]) != 2
                    or not set(rule["pair"]) <= {"via", "pad", "track", "pour"}
                )
            )
            or (check == "edge" and rule.get("process") not in ("score", "mill", "tab"))
            or (
                "unused" in rule
                and (
                    layer in (1, 2)
                    or not isinstance(rule["unused"], (list, tuple))
                    or set(rule["unused"]) - {d.source for d in drills if d.plated}
                )
            )
        ):
            unknown.append(dict(base, reason="unknown scope or missing copper"))
            continue
        scope = (
            check,
            layer,
            rule.get("process"),
            rule.get("relation"),
            tuple(sorted(rule.get("pair", ()))),
            rule.get("plated"),
        )
        if scope in scopes:
            raise ValueError("Conflicting process rules")
        scopes.add(scope)
        count = 0
        for data in _measure(
            board,
            index,
            layer,
            images[layer],
            drills,
            rule,
            limit + error,
            sections or {},
        ):
            row = {**base, **data}
            count += 1
            if row.get("status") == "excluded":
                excluded.append(row)
                continue
            if "reason" in row:
                unknown.append(row)
                continue
            delta = row["actual"] - limit
            row.update(
                margin=delta,
                status="failed"
                if delta < -error - 1e-10
                else "unresolved"
                if error and delta < error
                else "measured",
            )
            if row["status"] == "unresolved":
                row["reason"] = "threshold within uncertainty"
            matches = [
                e
                for e in exceptions
                if e.get("check") == check
                and e.get("layer") == layer
                and e.get("objects")
                and e["objects"] == row.get("objects")
                and e.get("reason")
            ]
            if matches:
                excluded.append(dict(row, exception=matches))
            else:
                rows.append(row)
        if not count:
            if check in ("tool", "slot_ratio", "ring", "finished", "legend_land") or (
                check in ("hole_gap", "hole_copper")
                and not any(d.plated == rule.get("plated", d.plated) for d in drills)
            ):
                unknown.append(dict(base, reason="empty target scope"))
            else:
                rows.append(dict(base, status="measured", candidates=0))
    return assessment(evidence, rules, rows, unresolved=unknown, excluded=excluded)
