"""Discrete, bounded footprint search with explicit movement authority."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from math import dist, isfinite, prod

from shapely import Point, STRtree
from shapely.affinity import rotate, translate

from ..copper import CopperBoard
from ..design import Design
from ..geometry import courtyard
from ._space import count, keepouts, length, pad, region, reservations

Pose = tuple[float, float, float]


@dataclass(frozen=True)
class Placement:
    design: Design
    poses: dict[str, Pose]
    score: float
    original_score: float
    evaluated: int
    feasible: int


def pose_grid(design: Design, ref: str, *, dx, dy, angles) -> tuple[Pose, ...]:
    """Offsets from the current component datum, absolute angles in degrees."""
    x, y, _ = design.pose(ref)
    return tuple((x + u, y + v, a) for u, v, a in product(dx, dy, angles))


def _transform(g, old, new):
    x, y, a = old
    u, v, b = new
    return translate(rotate(g, a - b, origin=(x, y)), u - x, v - y)


def _conflict(a, b, gap):
    return a.intersects(b) or a.distance(b) < gap - 1e-9


def optimize_placement(
    design: Design,
    choices,
    *,
    movable,
    links,
    courtyard_layer: int,
    spacing: float,
    edge: float,
    reserved=None,
    movement_weight: float = 0.0,
    max_combinations: int = 10000,
) -> Placement:
    """Minimize weighted pad distances plus datum displacement over a finite grid.

    Check the full product or reject it up front. Ties keep input order. Only
    courtyard constraints are optimized. Recheck electrical and assembly limits.
    """
    if (
        not choices
        or not choices.keys() <= set(movable)
        or not choices.keys() <= design.parts.keys()
    ):
        raise ValueError("Unknown part or move outside allowlist")
    length(spacing)
    length(movement_weight)
    refs = tuple(choices)
    if not all(len(choices[r]) for r in refs) or prod(
        len(choices[r]) for r in refs
    ) > count(max_combinations):
        raise ValueError("Empty or over-budget placement grid")
    links = tuple(links)
    if not links:
        raise ValueError("Supply weighted pad links")
    centres = {}
    for a, b, weight in links:
        length(weight, positive=True)
        for name in (a, b):
            centres[name] = pad(design, name).center

    def score(points):
        return sum(w * dist(points[a], points[b]) for a, b, w in links)

    original = {r: design.pose(r) for r in refs}
    result = design.fork()
    result.place(original, movable=refs, local=True)
    plan = CopperBoard.plan_geometry(design)
    allowed = region(plan.edge).buffer(-length(edge))
    fixed = list(reservations(design, reserved))
    for owner, side, kinds, area in keepouts(design):
        if owner in choices:
            raise ValueError("Moving footprint keepouts require separate review")
        if kinds & {"COMPONENT", "PAD"}:
            fixed.append((side, area))
    contours = {r: courtyard(design, r, courtyard_layer) for r in design.parts}
    fixed.extend(
        (f.layers[0], f.geometry) for r, f in contours.items() if r not in choices
    )
    obstacles = {l: STRtree([g for side, g in fixed if side == l]) for l in (1, 2)}
    options = []
    for ref in refs:
        f = contours[ref]
        layer = f.layers[0]
        tree = obstacles[layer]
        poses = []
        for new in choices[ref]:
            if len(new) != 3 or not all(
                type(v) in (int, float) and isfinite(v) for v in new
            ):
                raise ValueError("Invalid placement pose")
            g = _transform(f.geometry, original[ref], new)
            if not allowed.covers(g):
                continue
            if any(
                _conflict(g, tree.geometries[i], spacing)
                for i in tree.query(g.buffer(spacing))
            ):
                continue
            points = {
                n: _transform(Point(p), original[ref], new).coords[0]
                for n, p in centres.items()
                if n.rsplit(".", 1)[0] == ref
            }
            poses.append((tuple(new), layer, g, points))
        if not poses:
            raise ValueError(f"No feasible placement for {ref}")
        options.append(poses)
    best = None
    feasible = 0
    for evaluated, combination in enumerate(product(*options), 1):
        if any(
            l == side and _conflict(g, other, spacing)
            for i, (_, l, g, _) in enumerate(combination)
            for _, side, other, _ in combination[:i]
        ):
            continue
        feasible += 1
        points = centres.copy()
        poses = {}
        for ref, (new, _, _, pads) in zip(refs, combination, strict=True):
            poses[ref] = new
            points.update(pads)
        cost = score(points) + movement_weight * sum(
            dist(original[r][:2], poses[r][:2]) for r in refs
        )
        if best is None or cost < best[0] - 1e-9:
            best = cost, poses
    if best is None:
        raise ValueError("No jointly feasible placement")
    cost, poses = best
    result.place(poses, movable=refs, local=True)
    return Placement(result, poses, cost, score(centres), evaluated, feasible)
