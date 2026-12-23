"""Feature-aware top-layer refinement for vertical feed experiments."""

from bisect import bisect_left
from collections import Counter
from itertools import pairwise
from math import ceil, isfinite

import numpy as np
import shapely as sh

from .ports import top_pad


def contact_lines(settings, board, metal):
    """Anchor physical contacts and the exposed edges of each fitted part."""
    axes = [set(), set()]
    reserved = [set(), set()]
    contact = settings["mesh"]["rf"].get("contact_mm")

    def anchor(axis, value):
        if contact:
            left, center, right = (round(value + d, 7) for d in (-contact, 0, contact))
            axes[axis].update([left, right])
            reserved[axis].update([(left, center), (center, right)])

    def locate(spec):
        if "xy_mm" in spec:
            x, y = spec["xy_mm"]
        else:
            x, y = top_pad(board, spec)
        # Collapse coordinate roundoff across pads from different footprints.
        for axis, v in zip(axes, (x, y), strict=True):
            axis.add(round(v, 7))
        return (x, y)

    for port in settings["ports"]:
        if port["type"] != "vertical":
            raise ValueError("RF refinement requires vertical ports")
        for k, v in enumerate(locate(port)):
            anchor(k, v)
    for item in settings.get("loads", []):
        if item["model"] == "open":
            continue
        terms = item["terminals"]
        if len(terms) != 2:
            raise ValueError("Expected two fitted terminals")
        a, b = map(locate, terms)
        directions = [i for i in (0, 1) if abs(a[i] - b[i]) > 1e-7]
        if len(directions) != 1:
            raise ValueError("Load must span one axis")
        axis = directions[0]
        anchor(1 - axis, a[1 - axis])
        section = sh.LineString([a, b])
        free = section.difference(sh.union_all([metal[1, t["net"]] for t in terms]))
        if free.geom_type != "LineString" or free.is_empty:
            raise ValueError("Expected one free interval between load terminals")
        lo, hi = free.bounds[axis::2]
        if contact and (hi - lo) / contact > 100000:
            raise ValueError("Grid dimension exceeds limit")
        count = 1 if not contact else max(1, ceil((hi - lo) / (2 * contact) - 1e-7))
        points = [round(float(v), 7) for v in np.linspace(lo, hi, 2 * count + 1)]
        axes[axis].update(points)
        if contact:
            reserved[axis].update(pairwise(points))
    return axes, reserved


def align_edges(lines, fixed, weights, pitch, step):
    """Place long copper edges halfway between adjacent transverse samples."""
    locked = set(fixed)
    aligned = 0
    for edge, _ in weights.most_common():
        j = bisect_left(lines, edge)
        if j == 0 or j == len(lines):
            continue
        left, right = lines[j - 1 : j + 1]
        delta = 2 * edge - left - right
        if left in locked and right in locked:
            continue
        shift = delta / 2 if left not in locked and right not in locked else delta
        u = left if left in locked else left + shift
        v = right if right in locked else right + shift
        intervals = [v - u]
        if j >= 2 and left not in locked:
            intervals.append(u - lines[j - 2])
        if j + 1 < len(lines) and right not in locked:
            intervals.append(lines[j + 1] - v)
        # Give edges some latitude without creating very short time steps
        # or exceeding the global board spacing.
        if min(intervals) >= pitch * 0.55 and max(intervals) <= min(step, pitch * 1.25):
            lines[j - 1 : j + 1] = [u, v]
            locked.update([u, v])
            aligned += 1
    return aligned


def refine(grid, settings, board, metal, zs):
    """Refine the projections of the feed and the top dielectric on a tensor grid."""
    mesh = settings["mesh"]
    cfg = mesh["rf"]
    if not isinstance(cfg, dict) or set(cfg) - {"contact_mm", "surface_mm"} != {
        "nets",
        "pitch_mm",
        "depth_cells",
    }:
        raise ValueError("Expected RF nets, pitch_mm and depth_cells")
    nets, pitch, depth = cfg["nets"], cfg["pitch_mm"], cfg["depth_cells"]
    if (
        not isinstance(nets, list)
        or not nets
        or any(not isinstance(n, str) or not n or (1, n) not in metal for n in nets)
        or len(set(nets)) != len(nets)
    ):
        raise ValueError("Specify unique RF nets present on the top sheet")
    steps = mesh["max_step_mm"]
    if (
        type(pitch) not in (int, float)
        or not isfinite(pitch)
        or not 0 < pitch <= min(steps[:2])
        or type(depth) is not int
        or not 1 <= depth <= 128
    ):
        raise ValueError("Invalid RF pitch or depth")
    for key, maximum in [
        ("contact_mm", min(pitch * 1.25, *steps[:2])),
        ("surface_mm", steps[2]),
    ]:
        if key in cfg and (
            type(cfg[key]) not in (int, float) or not 0 < cfg[key] <= maximum
        ):
            raise ValueError(f"Invalid RF {key}")
    fixed, reserved = contact_lines(settings, board, metal)
    shapes = [metal[1, n] for n in nets]
    bounds = sh.total_bounds(shapes)
    weights = [Counter(), Counter()]
    for poly in shapes:
        for ring in sh.get_parts(sh.boundary(poly)):
            for a, b in pairwise(ring.coords):
                for k in range(2):
                    if abs(a[k] - b[k]) < 1e-7:
                        weights[k][round(a[k], 7)] += abs(a[1 - k] - b[1 - k])
    outline = sh.geometry.shape(board["edge"]).bounds
    spans = []
    counts = []
    for k in range(2):
        line = grid[k]
        lo, hi = outline[k::2]
        points = fixed[k]
        if any(not lo <= v <= hi for v in points):
            raise ValueError("Contact outside board")
        low = max(lo, min(points | {bounds[k]}) - steps[k])
        high = min(hi, max(points | {bounds[2 + k]}) + steps[k])
        i = max(bisect_left(line, low) - 1, line.index(lo))
        j = min(bisect_left(line, high), line.index(hi))
        points.update(
            v for v in mesh.get("xy"[k] + "_lines_mm", []) if line[i] < v < line[j]
        )
        points.update([line[i], line[j]])
        inner = [line[i]]
        for a, b in pairwise(sorted(points)):
            if (b - a) / pitch > 100000:
                raise ValueError("Grid dimension exceeds limit")
            n = 1 if (a, b) in reserved[k] else max(1, ceil((b - a) / pitch - 1e-7))
            if n + len(inner) > 100001:
                raise ValueError("Grid dimension exceeds limit")
            inner.extend(np.linspace(a, b, n + 1).tolist()[1:])
        counts.append(align_edges(inner, points, weights[k], pitch, steps[k]))
        spans.append([line[i], line[j]])
        line[i : j + 1] = inner
        if len(line) > 100001:
            raise ValueError("Grid dimension exceeds limit")
    z = grid[2]
    i, j = z.index(zs[-2]), z.index(zs[-1])
    if depth < j - i:
        raise ValueError("RF depth would coarsen the dielectric")
    if len(z) + depth - (j - i) > 100001:
        raise ValueError("Grid dimension exceeds limit")
    surface = cfg.get("surface_mm")
    if surface:
        if (
            depth < 2
            or surface >= zs[-1] - zs[-2]
            or j + 1 >= len(z)
            or surface > z[j + 1] - z[j] + 1e-7
        ):
            raise ValueError(
                "RF surface cells must fit the dielectric and first air gap"
            )
        if (zs[-1] - surface - zs[-2]) / (depth - 1) > steps[2] + 1e-7:
            raise ValueError("Increase RF depth to retain the base spacing")
        z[i:j] = np.linspace(zs[-2], zs[-1] - surface, depth).tolist()
        if z[i + depth + 1] - zs[-1] > surface + 1e-7:
            if len(z) >= 100001:
                raise ValueError("Grid dimension exceeds limit")
            z.insert(i + depth + 1, zs[-1] + surface)
    else:
        z[i : j + 1] = np.linspace(zs[-2], zs[-1], depth + 1).tolist()
    j = i + depth
    # Preserve the original dump heights while grading the first air interval.
    if j + 1 < len(z):
        n = ceil((z[j + 1] - z[j]) / (mesh["max_growth"] * (z[j] - z[j - 1])))
        if n > 1:
            if len(z) + n - 1 > 100001:
                raise ValueError("Grid dimension exceeds limit")
            z[j : j + 2] = np.linspace(z[j], z[j + 1], n + 1).tolist()
    return {"bounds_mm": spans, "aligned_edges": counts, "depth_cells": depth}


def grade(grid, limit):
    """Split abrupt transitions without displacing contacts or via samples."""
    for line in grid:
        for _ in range(32):
            d = np.diff(line)
            if min(d) <= 1e-7:
                raise ValueError("Unresolved RF anchors")
            ratios = d[1:] / d[:-1]
            indices = np.union1d(
                np.flatnonzero(ratios > limit + 1e-6) + 1,
                np.flatnonzero(ratios < 1 / (limit + 1e-6)),
            )
            if len(indices) == 0:
                break
            if len(line) + len(indices) > 100001:
                raise ValueError("Grid dimension exceeds limit")
            line[:] = sorted(line + [(line[j] + line[j + 1]) / 2 for j in indices])
        else:
            raise ValueError("Cannot grade the RF mesh within the growth limit")


def check_sampling(result):
    """Wall pinning, manual lines or grading may subdivide a reserved cell."""
    grid = result["grid"]
    options = result["settings"]["mesh"]["rf"]

    def check(axis, position, step):
        if step is None:
            return
        line = grid[axis]
        i = line.index(position)
        if (
            i == 0
            or i == len(line) - 1
            or abs(line[i] - line[i - 1] - step) > 1e-7
            or abs(line[i + 1] - line[i] - step) > 1e-7
        ):
            raise ValueError("RF contact sampling conflicts with another mesh line")

    step = options.get("contact_mm")
    for port in result["ports"]:
        for axis in range(2):
            check(axis, port["stop"][axis], step)
    for load in result["loads"]:
        axis = 1 - load["axis"]
        check(axis, load["start"][axis], step)
    check(2, result["layers"][1], options.get("surface_mm"))
