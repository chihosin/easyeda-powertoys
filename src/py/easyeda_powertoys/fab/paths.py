"""Placed paths. Each vertex carries the CCW sweep of the segment ending there."""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise
from typing import NamedTuple

MIL = 0.0254


class Vertex(NamedTuple):
    x: float
    y: float
    angle: float = 0

    def arc(self, start):
        dx, dy = self.x - start.x, self.y - start.y
        factor = (
            0.0
            if abs(self.angle) == 180
            else 0.5 / math.tan(math.radians(self.angle) / 2)
        )
        return (
            start.x + dx / 2 + dy * factor,
            start.y + dy / 2 - dx * factor,
            math.hypot(dx, dy) / (2 * math.sin(math.radians(abs(self.angle)) / 2)),
        )


Path = tuple[Vertex, ...]


@dataclass(frozen=True)
class Pose:
    x: float = 0
    y: float = 0
    angle: float = 0
    bottom: bool = False

    def point(self, x, y, sweep=0):
        """Footprint-local mil, Y up, to document mm, Y down."""
        a = math.radians(self.angle)
        c, s = math.cos(a), math.sin(a)
        if self.bottom:
            y, sweep = -y, -sweep
        return Vertex(
            self.x + MIL * (x * c - y * s), self.y - MIL * (x * s + y * c), sweep
        )

    def rotation(self, local):
        return self.angle + (-local if self.bottom else local)

    def layer(self, n):
        return ((n - 1) ^ 1) + 1 if self.bottom and 1 <= n <= 10 else n


def aperture(x, y, width, height, angle, kind, radius=0) -> Path:
    """Centered land or hole, dimensions in mm. Retain exact circular ends."""
    w, h = width / 2, height / 2
    if min(w, h) <= 0 or kind not in ("ELLIPSE", "OVAL", "RECT", "ROUND", "SLOT"):
        raise ValueError(f"Invalid aperture {kind} {width}x{height}")
    if kind == "ELLIPSE" and w != h:
        # Affine image of a circle. Bound the chord error to 0.0001 mm.
        turns = (
            max(4, math.ceil(math.pi / (4 * math.acos(1 - min(1, 0.0001 / max(w, h))))))
            * 4
        )
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        points = []
        for i in range(turns):
            t = 2 * math.pi * i / turns
            u, v = w * math.cos(t), h * math.sin(t)
            points.append(Vertex(x + u * c + v * s, y - u * s + v * c))
        return (*points, points[0])
    if kind == "ROUND" and w != h:
        raise ValueError("Noncircular ellipse")
    r = min(w, h) if kind != "RECT" else radius
    if not 0 <= r <= min(w, h):
        raise ValueError("Invalid corner radius")
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    points = []
    for dx, dy, a in (
        (-w + r, -h, 0),
        (w - r, -h, 0),
        (w, -h + r, -90),
        (w, h - r, 0),
        (w - r, h, -90),
        (-w + r, h, 0),
        (-w, h - r, -90),
        (-w, -h + r, 0),
        (-w + r, -h, -90),
    ):
        p = Vertex(x + dx * c + dy * s, y - dx * s + dy * c, a)
        if not points or p[:2] != points[-1][:2]:
            points.append(p)
    return tuple(points)


def native_path(raw, pose=Pose(), scale=1) -> Path:
    if raw[0] == "CIRCLE":
        _, x, y, r = raw
        p = pose.point(x * scale, y * scale)
        return aperture(p.x, p.y, r * 2 * MIL * scale, r * 2 * MIL * scale, 0, "ROUND")
    if raw[0] == "R":
        _, x, y, w, h, a, r = raw
        if type(a) not in (int, float) or not math.isfinite(a):
            raise ValueError("Invalid rectangle rotation")
        # Pro anchors R at the top left. Rotate the center offset in native Y-up mil.
        c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
        p = pose.point(
            (x + (w * c + h * s) / 2) * scale,
            (y + (w * s - h * c) / 2) * scale,
        )
        return aperture(
            p.x,
            p.y,
            w * MIL * scale,
            h * MIL * scale,
            pose.rotation(a),
            "RECT",
            r * MIL * scale,
        )
    pts = [pose.point(raw[0] * scale, raw[1] * scale)]
    i = 2
    while i < len(raw):
        a = 0
        if raw[i] == "ARC":
            a = raw[i + 1]
            if not 0 < abs(a) < 360:
                raise ValueError("Invalid arc sweep")
            i += 2
        elif raw[i] == "L":
            i += 1
        elif i == 2 or isinstance(raw[i], str):
            raise ValueError("Unsupported path operator")
        p = pose.point(raw[i] * scale, raw[i + 1] * scale, a)
        if p[:2] == pts[-1][:2]:
            if a:
                raise ValueError("Arc has zero chord")
        else:
            pts.append(p)
        i += 2
    if len(pts) < 2:
        raise ValueError("Collapsed path")
    return tuple(pts)


def bounds(paths):
    def points():
        for path in paths:
            for p in path:
                yield p[:2]
            for a, b in pairwise(path):
                if b.angle:
                    x, y, r = b.arc(a)
                    start = math.degrees(math.atan2(y - a.y, a.x - x))
                    for deg, dx, dy in [
                        (0, r, 0),
                        (90, 0, -r),
                        (180, -r, 0),
                        (270, 0, r),
                    ]:
                        if ((deg - start) * (1 if b.angle > 0 else -1)) % 360 <= abs(
                            b.angle
                        ):
                            yield x + dx, y + dy

    xs, ys = zip(*points())
    return min(xs), min(ys), max(xs), max(ys)


def profile(paths):
    """Stitch unordered outline records. A branch or an open chain is ambiguous."""

    def key(v):
        return round(v.x, 6), round(v.y, 6)

    rings = []
    remaining = list(paths)
    while remaining:
        ring = list(remaining.pop(0))
        while key(ring[-1]) != key(ring[0]):
            hits = [
                (i, end)
                for i, p in enumerate(remaining)
                for end in (0, -1)
                if key(p[end]) == key(ring[-1])
            ]
            if len(hits) != 1:
                raise ValueError(f"Open or branched board outline at {ring[-1]}")
            i, end = hits[0]
            p = remaining.pop(i)
            if end:
                ring.extend(
                    Vertex(a.x, a.y, -b.angle) for b, a in pairwise(reversed(p))
                )
            else:
                ring.extend(p[1:])
        rings.append(tuple(ring))
    if not rings:
        raise ValueError("Missing board outline")
    return sorted(rings, key=lambda p: bounds([p])[0])


def pad_stack(row, pose, layers):
    """Return enabled board layers and overrides in physical stack order."""
    from ..stackup import land_layers

    def mapped(n):
        if n not in layers:
            raise ValueError(f"Unsupported pad stack layer {n}")
        return layers[-1 - layers.index(n)] if pose.bottom else n

    if row["layerId"] != 12:
        if row.get("specialPad") or row.get("unusedInnerLayers"):
            raise ValueError("Unsupported pad span")
        return (mapped(row["layerId"]),), {}
    local = land_layers(row, layers)
    enabled = tuple(n for n in layers if mapped(n) in local)
    overrides = {}
    for entry in row["specialPad"]:
        n = mapped(entry["startLayer"])
        if (
            entry["startLayer"] != entry["endLayer"]
            or n not in enabled
            or n in overrides
        ):
            raise ValueError("Ambiguous pad span")
        overrides[n] = entry["pad"]
    return enabled, overrides


def expansion_mil(row, pose, layer, rules, film="SOLDER", via=False):
    side = "top" if pose.layer(layer) == 1 else "bottom"
    value = row.get(side + film.title() + "Expansion")
    if value is not None:
        return value
    rule = ("via" if via else "pad") + ("Top" if layer == 1 else "Bot") + "Expan"
    return rules.get(film, {}).get(rule)


def pad_corner_ratio(spec):
    """Pro RECT pads store the corner diameter as a percentage of the short side."""
    value = spec.get("radius")
    if value is None or spec["padType"] != "RECT":
        return 0
    if type(value) not in (int, float) or not 0 <= value <= 100:
        raise ValueError("Invalid pad corner percentage")
    return value / 200


def _film_axes(spec):
    """Pro 4.1.128 flashes ellipses as circles using the first axis."""
    if spec["padType"] == "ELLIPSE" and spec["height"] != spec["width"]:
        return {**spec, "height": spec["width"]}
    return spec


def film_spec(spec):
    """Convert native pad dimensions to aperture dimensions in mil."""
    if spec["padType"] == "RECT":
        radius = min(spec["width"], spec["height"]) * pad_corner_ratio(spec)
        return {**spec, "radius": radius}
    return _film_axes(spec)


class PlacedPad:
    """One pad on a board. Exact path queries do not load the geometry extra."""

    def __init__(self, ref, local_id, net, row, pose, layers, rules):
        self.ref = ref
        self.local_id = local_id
        self.net = net
        self.pin = row.get("num", "")
        self.plated = row["plated"]
        self.row = row
        self.pose = pose
        self.stack = layers
        self.rules = rules
        self.layers, self._overrides = pad_stack(row, pose, layers)

    @property
    def center(self):
        # Work in mm before rotating, as in the geometry engine. Exact
        # quadrants avoid shifting anchors by a floating-point unit.
        x, y = self.row["centerX"] * MIL, -self.row["centerY"] * MIL
        if self.pose.bottom:
            y = -y
        deg = self.pose.angle % 360
        if deg % 90 == 0:
            c, s = ((1, 0), (0, 1), (-1, 0), (0, -1))[int(deg // 90)]
        else:
            rad = deg * math.pi / 180
            c, s = math.cos(rad), math.sin(rad)
        return (x * c + y * s + self.pose.x, y * c - x * s + self.pose.y)

    def path_bounds(self):
        row = self.row
        pose = self.pose
        angle = row.get("padAngle", 0)
        paths = []
        for layer in self.layers:
            spec = self._overrides.get(layer, row["defaultPad"])
            if spec["padType"] == "POLYGON":
                if angle:
                    raise ValueError("Rotated custom pad")
                paths.append(native_path(spec["path"], pose))
            else:
                paths.append(
                    aperture(
                        *self.center,
                        spec["width"] * MIL,
                        spec["height"] * MIL,
                        pose.rotation(angle),
                        spec["padType"],
                        min(spec["width"], spec["height"])
                        * pad_corner_ratio(spec)
                        * MIL,
                    )
                )
        hole = row["hole"]
        if hole and hole["width"]:
            at = pose.point(
                row["centerX"] + row.get("padOffsetX", 0),
                row["centerY"] + row.get("padOffsetY", 0),
            )
            paths.append(
                aperture(
                    at.x,
                    at.y,
                    hole["width"] * MIL,
                    hole["height"] * MIL,
                    pose.rotation(angle + row.get("relativeAngle", 0)),
                    hole["holeType"],
                )
            )
        return bounds(paths)

    @cached_property
    def geometry(self):
        from ..design import physical_pad

        return physical_pad(
            self.ref,
            self.local_id,
            self.net,
            self.row,
            self.pose,
            self.stack,
            self.rules,
        )

    @cached_property
    def _film(self):
        from ..design import physical_pad

        row = self.row
        base = _film_axes(row["defaultPad"])
        special = [
            {**entry, "pad": _film_axes(entry["pad"])} for entry in row["specialPad"]
        ]
        if base is row["defaultPad"] and special == row["specialPad"]:
            return self.geometry
        return physical_pad(
            self.ref,
            self.local_id,
            self.net,
            {**row, "defaultPad": base, "specialPad": special},
            self.pose,
            self.stack,
            self.rules,
        )

    def film_land(self, layer):
        return self._film.land(layer)

    def film_opening_on(self, layer):
        return self._film.opening_on(layer)

    @property
    def copper(self):
        return self.geometry.copper

    @property
    def hole(self):
        from ..design import physical_drill

        if "geometry" in self.__dict__:
            return self.geometry.hole
        return physical_drill(self.row, self.pose)

    @property
    def opening(self):
        return self.geometry.opening

    def opening_on(self, layer):
        return self.geometry.opening_on(layer)

    def land(self, layer):
        return self.geometry.land(layer)
