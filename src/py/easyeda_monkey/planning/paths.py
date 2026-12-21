"""Deterministic local routing. Search and offset results are unfilled plans."""

from __future__ import annotations

from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import count as serials
from itertools import pairwise
from math import copysign, dist, isfinite

from shapely import LineString

from ..design import Design
from ._space import XY, Space, ViaSpec, check_layer, count, length, pad

_DIRECTIONS = ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1))


@dataclass(frozen=True)
class Route:
    design: Design
    legs: tuple[tuple[int, tuple[XY, ...]], ...]
    vias: tuple[XY, ...]
    length_mm: float
    expanded: int


def _compact(points):
    result = []
    for p in points:
        if len(result) >= 2:
            a, b = result[-2:]
            if abs(dist(a, b) + dist(b, p) - dist(a, p)) < 1e-12:
                result.pop()
        result.append(p)
    return tuple(result)


def _simplify(space, layer, points, width, bend_cost):
    """Replace short off-grid doglegs with a clear octilinear leg at no extra cost."""
    if len(points) < 3:
        return points
    a, b = points[0], points[-1]
    dx, dy = b[0] - a[0], b[1] - a[1]
    diagonal = min(abs(dx), abs(dy))
    if diagonal < 1e-9 or abs(abs(dx) - abs(dy)) < 1e-9:
        choices = [(a, b)]
    else:
        x, y = copysign(diagonal, dx), copysign(diagonal, dy)
        choices = [(a, (a[0] + x, a[1] + y), b), (a, (b[0] - x, b[1] - y), b)]
    budget = LineString(points).length + (len(points) - 2) * bend_cost
    for choice in choices:
        if LineString(choice).length + (
            len(choice) - 2
        ) * bend_cost <= budget + 1e-9 and space.track(layer, choice, width):
            return choice
    return points


def route(
    design: Design,
    start: str,
    end: str,
    *,
    layers,
    width: float,
    clearance: float,
    edge: float,
    step: float,
    via: ViaSpec | None = None,
    max_vias: int = 0,
    via_cost: float = 0.0,
    bend_cost: float = 0.0,
    reserved=None,
    max_nodes: int = 30000,
    bounds=None,
) -> Route:
    """Bounded eight-direction A* between pads, with exact off-grid escape at end.

    Costs are in equivalent mm. Bounds limit centre points. State retains the
    incoming direction and new barrel sites. A failed search proves no more
    than exhaustion of this grid or budget.
    """
    count(max_nodes)
    count(max_vias, minimum=0)
    length(width, positive=True)
    length(step, positive=True)
    length(via_cost)
    length(bend_cost)
    if max_vias and not isinstance(via, ViaSpec):
        raise ValueError("Supply via dimensions")
    layers = tuple(check_layer(design, l) for l in layers)
    if not layers or len(set(layers)) != len(layers):
        raise ValueError("Supply distinct routing layers")
    first, last = pad(design, start), pad(design, end)
    if first.net != last.net or start == end or dist(first.center, last.center) < 1e-9:
        raise ValueError("Supply distinct pads of one net")
    if not all(set(p.layers).intersection(layers) for p in (first, last)):
        raise ValueError("Pads outside requested layers")
    space = Space(design, first.net, clearance, edge, reserved)
    x0, y0 = first.center
    goal = last.center
    left, top, right, bottom = space.area.bounds if bounds is None else bounds

    if not all(
        type(v) in (float, int) and isfinite(v) for v in (left, top, right, bottom)
    ):
        raise ValueError("Bounds must be finite coordinates")

    def inside(p):
        return left <= p[0] <= right and top <= p[1] <= bottom

    if not inside(first.center) or not inside(goal):
        raise ValueError("Bounds exclude endpoints")
    queue, best, parent = [], {}, {}
    serial = serials()

    def push(prev, key, point, g):
        if g < best.get(key, float("inf")):
            best[key] = g
            parent[key] = prev
            h = dist(point, goal)
            heappush(queue, (g + h, h, next(serial), g, key, point))

    for layer in layers:
        if layer in first.layers:
            push(None, (0, 0, layer, None, ()), first.center, 0.0)
    edges, sites = {}, {}
    expanded = 0
    while queue:
        _, h, _, cost, state, pt = heappop(queue)
        if cost != best[state]:
            continue
        i, j, layer, direction, barrels = state
        if i is None:
            break
        if expanded >= max_nodes:
            raise ValueError(f"Search budget exhausted at {expanded} nodes")
        expanded += 1
        moves = [
            (i + dx, j + dy, (x0 + (i + dx) * step, y0 + (j + dy) * step), (dx, dy))
            for dx, dy in _DIRECTIONS
        ]
        if layer in last.layers and h <= 1.5 * step:
            moves.append((None, None, goal, (goal[0] - pt[0], goal[1] - pt[1])))
        for u, v, q, heading in moves:
            if u is not None and (
                not inside(q) or dist(q, goal) < 1e-9 and layer in last.layers
            ):
                continue
            bend = 0.0
            if direction:
                dx, dy = direction
                a, b = heading
                if dx * a + dy * b < -1e-10:
                    continue
                if abs(dx * b - dy * a) > 1e-10:
                    bend = bend_cost
            new = (u, v, layer, heading, barrels)
            g = cost + dist(pt, q) + bend
            if g >= best.get(new, float("inf")):
                continue
            key = (layer, min(pt, q), max(pt, q))
            if key not in edges:
                edges[key] = space.track(layer, [pt, q], width)
            if edges[key]:
                push(state, new, q, g)
        if (
            via
            and len(barrels) < max_vias
            and direction
            and all(dist(pt, b) >= via.diameter + clearance for b in barrels)
        ):
            if pt not in sites:
                sites[pt] = space.via(pt, via)
            if sites[pt]:
                for target in layers:
                    if target != layer:
                        push(
                            state,
                            (i, j, target, None, (*barrels, pt)),
                            pt,
                            cost + via_cost,
                        )
    else:
        raise ValueError(f"No route after {expanded} nodes")
    path = []
    while state is not None:
        i, j, layer, _, _ = state
        path.append((layer, goal if i is None else (x0 + i * step, y0 + j * step)))
        state = parent[state]
    result = design.fork()
    legs = []
    length_mm = 0.0
    points = []
    active = path[-1][0]
    for layer, p in reversed(path):
        if active != layer:
            legs.append((active, _compact(points)))
            points = []
            active = layer
            result.via(first.net, *p, via.diameter, via.drill)
        points.append(p)
    legs.append((active, _compact(points)))
    legs = [
        (layer, _simplify(space, layer, points, width, bend_cost))
        for layer, points in legs
    ]
    for layer, points in legs:
        if not space.track(layer, points, width):
            raise ValueError("Route lost clearance after compaction")
        result.trace(first.net, layer, width, points)
        length_mm += LineString(points).length
    return Route(result, tuple(legs), barrels, length_mm, expanded)


@dataclass(frozen=True)
class PairRoute:
    design: Design
    paths: tuple[tuple[XY, ...], tuple[XY, ...]]
    lengths_mm: tuple[float, float]
    skew_mm: float
    minimum_gap_mm: float


def differential_route(
    design: Design,
    nets,
    spine,
    *,
    layer: int,
    width: float,
    gap: float,
    clearance: float,
    edge: float,
    leads=((), ()),
    tails=((), ()),
    max_skew: float | None = None,
    reserved=None,
) -> PairRoute:
    """Offset an oriented spine to its negative and positive normal, respectively.

    Leads and tails are ordered waypoints (mm or REF.PIN) outside the spine.
    Skew covers generated lines only. Measure the full pad paths after refill.
    """
    check_layer(design, layer)
    length(width, positive=True)
    length(gap, positive=True)
    if (
        isinstance(nets, str)
        or len(nets) != 2
        or nets[0] == nets[1]
        or len(leads) != 2
        or len(tails) != 2
    ):
        raise ValueError("Supply two distinct nets and two fanouts per end")
    centre = LineString(spine)
    if (
        centre.has_z
        or not centre.is_valid
        or not centre.is_simple
        or centre.is_ring
        or any(dist(a, b) < 1e-9 for a, b in pairwise(centre.coords))
    ):
        raise ValueError("Invalid pair spine")
    offset = (width + gap) / 2
    paths, lines = [], []
    for net, sign, lead, tail in zip(nets, (-1, 1), leads, tails, strict=True):
        space = Space(design, net, clearance, edge, reserved)
        curve = centre.offset_curve(sign * offset, join_style="mitre")
        if curve.geom_type != "LineString" or curve.is_empty or not curve.is_simple:
            raise ValueError("Split pair offset")
        pts = list(curve.coords)
        if dist(pts[-1], centre.coords[0]) < dist(pts[0], centre.coords[0]):
            pts.reverse()
        if (
            any(
                abs(dist(a, b) - offset) > 1e-7
                for a, b in [(pts[0], centre.coords[0]), (pts[-1], centre.coords[-1])]
            )
            or curve.distance(centre) < offset - 1e-7
        ):
            raise ValueError("Truncated pair offset")
        path = tuple(design.resolve_trace(net, layer, width, [*lead, *pts, *tail]))
        line = LineString(path)
        if not line.is_simple or line.is_ring or not space.track(layer, path, width):
            raise ValueError(f"Blocked or folded pair leg {net}")
        paths.append(path)
        lines.append(line)
    actual = lines[0].distance(lines[1]) - width
    if actual < max(gap, clearance) - 1e-8:
        raise ValueError("Pair gap violated")
    lengths = tuple(g.length for g in lines)
    skew = abs(lengths[0] - lengths[1])
    if max_skew is not None and skew > length(max_skew) + 1e-9:
        raise ValueError("Pair skew exceeded")
    result = design.fork()
    for net, points in zip(nets, paths, strict=True):
        result.trace(net, layer, width, points)
    return PairRoute(result, tuple(paths), lengths, skew, actual)
