"""Conservative checks and optional local refinement for plated through holes."""

import numpy as np
import shapely as sh


def local_nodes(x, y, polygon):
    a, b, c, d = polygon.bounds
    return x[(x >= a) & (x <= c)], y[(y >= b) & (y <= d)]


def pin_walls(holes, grid, plate):
    """Keep the base grid and insert coordinates at the middle of missed walls."""
    x, y = map(np.asarray, grid[:2])

    def clearance(coord, lines):
        distance = np.min(abs(lines - coord))
        return np.inf if distance <= 1e-7 else distance

    def insert(lines, coord):
        if np.isinf(clearance(coord, lines)):
            return lines
        if len(lines) >= 100001:
            raise ValueError("Grid dimension exceeds limit")
        return np.insert(lines, np.searchsorted(lines, coord), coord)

    def score(pt):
        # Maximize the smallest new gap. Prefer a single extra grid line on ties.
        dx, dy = clearance(pt.x, x), clearance(pt.y, y)
        return min(dx, dy), max(dx, dy)

    for hole in holes:
        if not hole["plated"]:
            continue
        bore = sh.geometry.shape(hole["shape"])
        outer = bore.buffer(plate)
        xx, yy = local_nodes(x, y, outer)
        if np.any(
            sh.intersects_xy(outer, xx[:, None], yy)
            & ~sh.intersects_xy(bore, xx[:, None], yy)
        ):
            continue
        mid = bore.buffer(plate / 2).exterior
        a, b, c, d = outer.bounds
        # Sample the perimeter and intersections with existing X and Y lines.
        candidates = list(
            sh.line_interpolate_point(mid, np.linspace(0, 1, 120), normalized=True)
        )
        for value in xx:
            candidates.extend(
                sh.get_parts(mid.intersection(sh.LineString([(value, b), (value, d)])))
            )
        for value in yy:
            candidates.extend(
                sh.get_parts(mid.intersection(sh.LineString([(a, value), (c, value)])))
            )
        point = max(
            (pt for pt in candidates if isinstance(pt, sh.Point) and not pt.is_empty),
            key=score,
        )
        x = insert(x, point.x)
        y = insert(y, point.y)
    grid[:2] = [x.tolist(), y.tolist()]


def drill_issues(holes, grid, plate):
    """Necessary node coverage test. It does not establish Yee-edge connectivity."""
    x, y = map(np.asarray, grid[:2])
    issues = []
    for hole in holes:
        bore = sh.geometry.shape(hole["shape"])
        outer = bore.buffer(plate) if hole["plated"] else bore
        xx, yy = local_nodes(x, y, outer)
        xx = xx[:, None]
        air = sh.intersects_xy(bore, xx, yy)
        missing = []
        if not np.any(air):
            missing.append("bore")
        if hole["plated"] and not np.any(sh.intersects_xy(outer, xx, yy) & ~air):
            missing.append("wall")
        if missing:
            issues.append(
                {
                    "id": hole["id"],
                    "net": hole["net"],
                    "missing": missing,
                    "bounds_mm": bore.bounds,
                }
            )
    return issues


def merge_slivers(solids, grid):
    """Rejoin virtual cuts that isolate a fragment without a planar Yee edge.

    A physical island with no sampled edge must remain visible to the solver.
    Never join different sheets, fill a hole or discard material.
    """
    x, y = map(np.asarray, grid[:2])
    lattices = [((x[1:] + x[:-1]) / 2, y), (x, (y[1:] + y[:-1]) / 2)]

    def sampled(p):
        sh.prepare(p)
        for xx, yy in lattices:
            u, v = local_nodes(xx, yy, p)
            if not len(u) or not len(v):
                continue
            for i in range(0, len(u), 64):
                if sh.intersects_xy(p, u[i : i + 64, None], v).any():
                    return True
        return False

    count = 0
    for body in solids:
        if body["kind"] != "sheet" or len(body["polygons"]) < 2:
            continue
        pieces = [sh.Polygon(coords) for coords in body["polygons"]]
        missing = {i for i, p in enumerate(pieces) if not sampled(p)}
        while missing:
            before = len(missing)
            for i in sorted(missing):
                piece = pieces[i]
                for j, other in enumerate(pieces):
                    if j == i or other is None or not piece.touches(other):
                        continue
                    merged = piece.union(other)
                    if not isinstance(merged, sh.Polygon) or merged.interiors:
                        continue
                    pieces[j] = merged
                    pieces[i] = None
                    missing.remove(i)
                    count += 1
                    break
            if len(missing) == before:
                break
        body["polygons"] = [
            list(p.exterior.coords)[:-1] for p in pieces if p is not None
        ]
    return count


def check_contacts(model, geometry, metal):
    """Screen vertical-port paths using planar edge midpoints and through walls.

    This is a conservative geometric check, independent of the solver's material
    rasterizer. Only terminals sharing a net must connect. Keep isolated copper.
    """
    x, y = map(np.asarray, model["grid"][:2])
    layers = geometry["layer_ids"]
    plane = len(x) * len(y)
    count = plane * len(layers)
    owner = np.zeros(count, dtype=np.int32)
    parent = np.arange(count)
    names = {}

    def samples(shape, u, v):
        a, b, c, d = shape.bounds
        i, j = np.searchsorted(u, a), np.searchsorted(u, c, side="right")
        k, r = np.searchsorted(v, b), np.searchsorted(v, d, side="right")
        sh.prepare(shape)
        ix, iy = np.nonzero(sh.intersects_xy(shape, u[i:j, None], v[None, k:r]))
        return (ix + i) * len(y) + iy + k

    def roots_of(nodes):
        while np.any(parent[nodes] != nodes):
            parent[nodes] = parent[parent[nodes]]
            nodes = parent[nodes]
        return nodes

    def join(net, a, b):
        if not len(a):
            return
        key = names.setdefault(net, len(names) + 1)
        for nodes in (a, b):
            previous = owner[nodes]
            if np.any((previous != 0) & (previous != key)):
                raise ValueError(f"Mesh bridge between nets at {net!r}")
            owner[nodes] = key
        # Join roots, always pointing toward a smaller index to avoid cycles.
        while True:
            a, b = roots_of(a), roots_of(b)
            mask = a != b
            if not mask.any():
                break
            a, b = a[mask], b[mask]
            np.minimum.at(parent, np.maximum(a, b), np.minimum(a, b))

    mid_x = (x[1:] + x[:-1]) / 2
    mid_y = (y[1:] + y[:-1]) / 2
    for (layer, net), shape in metal.items():
        offset = layers.index(layer) * plane
        for u, v, stride in ((mid_x, y, len(y)), (x, mid_y, 1)):
            starts = samples(shape, u, v) + offset
            join(net, starts, starts + stride)
    for hole in geometry["holes"]:
        if hole["plated"]:
            bore = sh.geometry.shape(hole["shape"])
            wall = bore.buffer(model["materials"]["plating_mm"])
            indices = np.setdiff1d(samples(wall, x, y), samples(bore, x, y))
            for layer in range(1, len(layers)):
                join(hole["net"], indices, indices + layer * plane)

    roots = {}

    def contact(net, layer, point):
        node = layer * plane + np.searchsorted(x, point[0]) * len(y)
        node += np.searchsorted(y, point[1])
        if owner[node] != names.get(net):
            raise ValueError(f"Missing mesh contact on {net!r}")
        while parent[node] != node:
            node = parent[node]
        if roots.setdefault(net, node) != node:
            raise ValueError(f"Disconnected mesh contacts on {net!r}")

    settings = model["settings"]
    for spec, port in zip(settings["ports"], model["ports"], strict=True):
        if spec["type"] == "vertical":
            contact(spec["return"], 1, port["start"])
            contact(spec["net"], 0, port["stop"])
    fitted = (v for v in settings.get("loads", []) if v["model"] != "open")
    for part, load in zip(fitted, model["loads"], strict=True):
        for term, end in zip(part["terminals"], ("start", "stop"), strict=True):
            contact(term["net"], 0, load[end])
