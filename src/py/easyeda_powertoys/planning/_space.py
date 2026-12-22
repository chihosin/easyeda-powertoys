"""Shared collision predicates for unfilled candidate geometry, in board mm."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from math import isfinite

from shapely import LineString, Point, STRtree, box, prepare

from ..copper import CopperBoard, Trace
from ..geometry import _JUNCTION_TOLERANCE, _primitives
from ..quality import routing_profile

XY = tuple[float, float]


def length(value, *, positive=False):
    if (
        type(value) not in (float, int)
        or not isfinite(value)
        or value < 0
        or (positive and not value)
    ):
        raise ValueError("Invalid distance or weight")
    return value


def count(value, *, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"Expected integer >= {minimum}")
    return value


def check_layer(design, layer):
    if type(layer) is not int or layer not in design.layers:
        raise ValueError(f"Unknown copper layer {layer}")
    return layer


def check_net(design, net):
    if not isinstance(net, str) or not net.strip() or net not in design.net_names:
        raise ValueError(f"Unknown net {net}")


def pad(design, name):
    if not isinstance(name, str) or "." not in name:
        raise ValueError("Expected REF.PIN")
    return design.pad(*name.rsplit(".", 1))


def region(shape):
    if (
        shape.geom_type not in ("Polygon", "MultiPolygon")
        or not shape.is_valid
        or shape.is_empty
        or shape.has_z
    ):
        raise ValueError("Expected valid non-empty planar region")
    return shape


def keepouts(design):
    for owner, layer, kinds, area in design.keepouts():
        if not kinds or kinds - {
            "TRACK",
            "VIA",
            3,
            "COPPER",
            "FILL",
            "PLANE",
            "COMPONENT",
            "PAD",
        }:
            raise ValueError("Unknown or empty prohibition")
        yield owner, layer, kinds, region(area)


def reservations(design, reserved):
    if reserved is not None:
        for layer, area in reserved.items():
            yield check_layer(design, layer), region(area)


@dataclass(frozen=True)
class ViaSpec:
    """Normal through via dimensions in mm."""

    diameter: float
    drill: float

    def __post_init__(self):
        if length(self.drill, positive=True) >= length(self.diameter, positive=True):
            raise ValueError("Drill must be smaller than the via")


class Space:
    """Check whole line segments and the full barrel on every copper layer.

    Same-net copper is joinable. Via sites avoid even same-net lands and holes.
    Pours change on refill and are deliberately absent from this model.
    """

    def __init__(self, design, net, clearance, edge, reserved):
        check_net(design, net)
        self.gap = length(clearance)
        self.edge = length(edge)
        plan = CopperBoard.plan_geometry(design)
        self.net = net
        self.same = {layer: [] for layer in design.layers}
        for trace in plan.traces:
            if trace.net == net:
                self.same[trace.layer].append(trace)
        self.centerlines = {
            layer: STRtree([LineString((t.a, t.b)) for t in traces])
            for layer, traces in self.same.items()
            if traces
        }
        self.area = region(plan.edge)
        prepare(self.area)
        self.border = self.area.boundary
        tracks = {layer: [] for layer in design.layers}
        vias = []
        for f in _primitives(plan, design.layers):
            if f.kind == "opening":
                continue
            if f.net != net or f.kind in ("hole", "pad", "via"):
                vias.append(f.geometry)
            if f.net != net:
                for layer in f.layers:
                    tracks[layer].append(f.geometry)
        for _, layer, kinds, area in keepouts(design):
            if kinds & {"TRACK", "COPPER"}:
                tracks[layer].append(area)
            if kinds & {"VIA", 3, "COPPER"}:
                vias.append(area)
        for layer, area in reservations(design, reserved):
            tracks[layer].append(area)
            vias.append(area)
        self.tracks = {layer: STRtree(items) for layer, items in tracks.items()}
        self.vias = STRtree(vias)

    def _clear(self, shape, radius, tree):
        if (
            not self.area.covers(shape)
            or self.border.distance(shape) < radius + self.edge - 1e-9
        ):
            return False
        distance = radius + self.gap
        a, b, c, d = shape.bounds
        return all(
            shape.distance(tree.geometries[i]) >= distance - 1e-9
            for i in tree.query(
                box(a - distance, b - distance, c + distance, d + distance)
            )
        )

    def track(self, layer, points, width):
        line = LineString(points)
        if not self._clear(line, width / 2, self.tracks[layer]):
            return False
        tree = self.centerlines.get(layer)
        near = (
            []
            if tree is None
            else tree.query(line, predicate="dwithin", distance=_JUNCTION_TOLERANCE)
        )
        if len(points) == 2 and not len(near):
            return True
        added = [Trace(self.net, layer, width, a, b) for a, b in pairwise(points)]
        traces = added + [self.same[layer][i] for i in near]
        profile = routing_profile(traces, shorter_than=0)
        # Ignore pre-existing angles unless the proposed leg contributes a ray.
        return not any(
            min(hit["tracks"]) < len(added) for hit in profile["acute_junctions"]
        )

    def via(self, xy, spec):
        return self._clear(Point(xy), spec.diameter / 2, self.vias)
