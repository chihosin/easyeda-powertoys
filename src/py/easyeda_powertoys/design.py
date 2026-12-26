"""Parametric Pro source plan. Coordinates in mm, Y down, angles CCW."""

from __future__ import annotations

import json
import math
from copy import deepcopy
from dataclasses import dataclass
from itertools import pairwise

from shapely import LineString, Point, Polygon, box
from shapely.affinity import rotate, scale, translate

from .eprj3 import Documents
from .layout import _native_path
from .stackup import Stackup, _layers, copper_ids, through_span

MIL = 0.0254


def pour_orders(priorities):
    """Map a full set of higher-first zone priorities to Pro lower-first orders.

    Equal priorities keep the same rank. Pass the combined set for overlapping
    zones. Design.pour and bound Zone.priority use raw Pro order values.
    """
    values = set()
    for priority in priorities:
        if type(priority) is not int or priority < 0:
            raise ValueError("Expected nonnegative integer zone priorities")
        values.add(priority)
    return {p: i for i, p in enumerate(sorted(values, reverse=True), start=1)}


def records(doc, kind):
    return [(h, r) for h, r in doc if h["type"] == kind]


def path_points(path):
    if path and path[0] == "CIRCLE":
        _, x, y, r = path
        if r <= 0:
            raise ValueError("Invalid radius")
        return list(
            Point(x * MIL, -y * MIL).buffer(r * MIL, quad_segs=96).exterior.coords
        )
    if path and path[0] == "R":
        _, x, y, width, height, angle, r = path
        if (
            type(angle) not in (int, float)
            or not math.isfinite(angle)
            or not 0 <= 2 * r <= min(width, height)
            or min(width, height) <= 0
        ):
            raise ValueError("Unsupported rounded rectangle")
        if 2 * r == min(width, height):
            centers = [
                ((x + r) * MIL, (-y + r) * MIL),
                ((x + width - r) * MIL, (-y + height - r) * MIL),
            ]
            core = Point(centers[0]) if width == height else LineString(centers)
        else:
            core = box(
                (x + r) * MIL,
                (-y + r) * MIL,
                (x + width - r) * MIL,
                (-y + height - r) * MIL,
            )
        rect = core.buffer(r * MIL, quad_segs=96)
        if angle:
            rect = rotate(rect, -angle, origin=(x * MIL, -y * MIL))
        return list(rect.exterior.coords)
    points = _native_path(path)
    if not points:
        raise ValueError(f"Unsupported Pro path: {path[:8]}")
    return [(x * MIL, -y * MIL) for x, y in points]


def outline(doc):
    from shapely.ops import polygonize_full

    paths = [
        LineString(path_points(r["path"]))
        for _, r in records(doc, "POLY")
        if r["layerId"] == 11
    ]
    if any(r["layerId"] == 11 for t in ("ARC", "LINE") for _, r in records(doc, t)):
        raise ValueError("Non-POLY board edge")
    polys, cut, dangles, bad = polygonize_full(paths)
    if not paths or not all(x.is_empty for x in (cut, dangles, bad)):
        raise ValueError("Incomplete board outline")
    result = Polygon()
    for poly in polys.geoms:
        result = result.symmetric_difference(Polygon(poly.exterior))
    return result


def shape(spec):
    kind = spec["padType"]
    if kind == "POLYGON":
        result = Polygon(path_points(spec["path"]))
        if not result.is_valid:
            raise ValueError("Invalid polygon pad")
        return result
    x, y = spec["width"] * MIL / 2, spec["height"] * MIL / 2
    if min(x, y) <= 0:
        raise ValueError("Invalid pad size")
    if kind == "RECT" and not spec.get("radius"):
        return box(-x, -y, x, y)
    if kind == "ELLIPSE" or (kind == "ROUND" and x == y):
        return scale(Point(0, 0).buffer(1, quad_segs=48), x, y)
    if kind == "OVAL":
        a, b = x - min(x, y), y - min(x, y)
        return LineString([(-a, -b), (a, b)]).buffer(min(x, y), quad_segs=48)
    raise ValueError(f"Unsupported pad {spec}")


@dataclass(frozen=True)
class Pad:
    ref: str
    pin: str
    net: str
    layers: tuple
    center: tuple
    copper: object
    opening: object
    hole: object
    plated: bool
    layer_shapes: tuple = ()
    local_id: str | None = None
    mask_expansions: tuple = ()

    def opening_on(self, layer):
        """Resolve one solder mask in board space. opening is the old envelope."""
        mil = dict(self.mask_expansions).get(layer)
        if mil is None:
            raise ValueError(
                f"Unresolved mask opening for {self.ref}.{self.pin} on {layer}"
            )
        return self.land(layer).buffer(mil * MIL, quad_segs=48)

    def land(self, layer):
        if layer not in self.layers:
            raise ValueError("Pad not on this layer")
        return dict(self.layer_shapes).get(layer, self.copper)


def _land_shape(spec):
    if spec["padType"] == "RECT" and spec.get("radius"):
        w, h = spec["width"] * MIL / 2, spec["height"] * MIL / 2
        r = spec["radius"] * MIL
        if not 0 < r <= min(w, h):
            raise ValueError("Invalid corner radius")
        if r == min(w, h):
            return shape({**spec, "padType": "OVAL"})
        return box(-w + r, -h + r, w - r, h - r).buffer(r, quad_segs=48)
    return shape(spec)


def _world_transform(pose):
    def world(g):
        if pose.bottom:
            g = scale(g, yfact=-1, origin=(0, 0))
        return translate(rotate(g, -(pose.angle % 360), origin=(0, 0)), pose.x, pose.y)

    return world


def physical_drill(r, pose):
    """Resolve the drill independently of unsupported or ambiguous land shapes."""
    dx, dy = r["centerX"] * MIL, -r["centerY"] * MIL
    world = _world_transform(pose)
    hole = r["hole"]
    drill = Polygon()
    if hole and (hole["width"] or hole.get("height", 0)):
        cut = shape(
            {
                "padType": {"SLOT": "OVAL", "ROUND": "ROUND"}[hole["holeType"]],
                "width": hole["width"],
                "height": hole["height"],
            }
        )
        drill = world(
            translate(
                rotate(cut, -(r["relativeAngle"] + r["padAngle"]), origin=(0, 0)),
                dx + r["padOffsetX"] * MIL,
                dy - r["padOffsetY"] * MIL,
            )
        )
    return drill


def physical_pad(ref, local_id, net, r, pose, layers, rules):
    """Project one native definition without resolving any unrelated pad."""
    from .fab.paths import expansion_mil, pad_stack

    enabled, specs = pad_stack(r, pose, layers)
    dx, dy = r["centerX"] * MIL, -r["centerY"] * MIL

    world = _world_transform(pose)

    def placed(spec):
        g = _land_shape(spec)
        if spec["padType"] != "POLYGON":
            g = translate(rotate(g, -r["padAngle"], origin=(0, 0)), dx, dy)
        elif r["padAngle"]:
            raise ValueError("Rotated custom pad")
        return world(g)

    geo = placed(r["defaultPad"])
    overrides = {n: placed(spec) for n, spec in specs.items()}
    drill = physical_drill(r, pose)
    mask = (
        max(r.get("topSolderExpansion") or 0, r.get("bottomSolderExpansion") or 0) * MIL
    )
    expansions = tuple(
        (i, expansion_mil(r, pose, i, rules)) for i in (1, 2) if i in enabled
    )
    return Pad(
        ref,
        r["num"],
        net,
        enabled,
        world(Point(dx, dy)).coords[0],
        geo,
        geo.buffer(mask),
        drill,
        r["plated"],
        tuple(overrides.items()),
        local_id,
        expansions,
    )


def mask_rules(doc):
    defaults = [
        b["ruleContext"]
        for h, b in records(doc, "RULE")
        if b.get("ruleState") == "DEFAULT" and json.loads(h["id"])[1] == "SOLDER"
    ]
    if len(defaults) > 1:
        raise ValueError("Ambiguous SOLDER expansion")
    return {"SOLDER": defaults[0]} if defaults else {}


def finite(*values):
    if not all(math.isfinite(v) for v in values):
        raise ValueError("Non-finite plan coordinate")


def native_loop(points):
    points = list(points)
    for x, y in points:
        finite(x, y)
    ring = Polygon(points)
    if not ring.is_valid or ring.is_empty:
        raise ValueError("Invalid boundary")
    xy = [value for x, y in ring.exterior.coords for value in (x / MIL, -y / MIL)]
    return [xy[:2] + ["L"] + xy[2:]]


class Design:
    """Edit a fresh in-memory candidate, leaving the input file closed."""

    def __init__(self, docs: Documents, *, stackup=None):
        self._initialize(deepcopy(docs), stackup)

    @classmethod
    def _from_stream(cls, stream):
        """Parse the original bytes into private records, never borrow editable atoms."""
        from .eprj3 import Stream, _CandidateStream

        if isinstance(stream, _CandidateStream):
            owned = stream._private_records()
        else:
            private = Stream.parse(stream.encode())
            owned = {
                uid: [(a.header, a.body) for a in rows]
                for uid, rows in private.active.items()
            }
        result = cls.__new__(cls)
        result._initialize(owned, None)
        return result

    def _initialize(self, docs, stackup):
        self.docs = docs
        self.authorized = set()
        (self.doc,) = [d for d in docs.values() if d[0][1]["docType"] == "PCB"]
        self.stackup = Stackup.read(self.doc, stackup) if stackup is not None else None
        self.layers = self.stackup.layers if self.stackup else copper_ids(self.doc)
        self.parts = {}
        self.attrs = {}
        self._attr_ids = {}
        for h, r in records(self.doc, "ATTR"):
            self.attrs.setdefault(r["parentId"], {})[r["key"]] = r
            self._attr_ids[r["parentId"], r["key"]] = h.get("id")
        for h, r in records(self.doc, "COMPONENT"):
            attrs = self.attrs[h["id"]]
            name = attrs["Designator"]["value"]
            if not name or name in self.parts:
                raise ValueError("Missing or duplicate designator")
            if r["layerId"] not in (1, 2):
                raise ValueError(f"Unsupported mirrored footprint {name}")
            self.parts[name] = (h["id"], r, docs[attrs["Footprint"]["value"]])
        self.nets = {}
        for h, r in records(self.doc, "PAD_NET"):
            _, owner, pin, local = json.loads(h["id"])
            key = owner, pin, local
            if key in self.nets:
                raise ValueError("Ambiguous pad net")
            self.nets[key] = r["padNet"]
        self.ids = {h.get("id") for h, r in self.doc}
        self.ticket = max(h.get("ticket", 0) for h, r in self.doc)
        self.needs_repour = False
        self.net_names = set(self.nets.values()) - {""}

    def fork(self) -> Design:
        """Branch from this state, keeping internal aliases and pending invalidations."""
        return deepcopy(self)

    def _invalidate_fills(self):
        if not self.needs_repour and records(self.doc, "POUR"):
            self.doc[:] = [(h, r) for h, r in self.doc if h["type"] != "POURED"]
            self.needs_repour = True

    def pose(self, ref):
        _, c, _ = self.parts[ref]
        return (c["x"] * MIL, -c["y"] * MIL, c["angle"] % 360)

    def place(self, poses, *, movable, local=False):
        if not poses.keys() <= set(movable):
            raise ValueError("Move outside allowlist")
        for ref, (x, y, a) in poses.items():
            finite(x, y, a)
            owner, component, _ = self.parts[ref]
            if component["locked"] or any(
                b.get("locked") and (b["valueVisible"] or b["keyVisible"])
                for b in self.attrs[owner].values()
            ):
                raise ValueError(f"Locked {ref}")
        if poses:
            if local and any(self.attached(ref) for ref in poses):
                raise ValueError("Remove incident routing")
            if not local and (
                records(self.doc, "VIA")
                or any(
                    r["layerId"] in self.layers
                    for kind in ("LINE", "ARC")
                    for _, r in records(self.doc, kind)
                )
            ):
                raise ValueError("Remove routing before placement")
            self._invalidate_fills()
        for ref, (x, y, a) in poses.items():
            owner, c, _ = self.parts[ref]
            x0, y0, a0 = self.pose(ref)
            delta = a - a0
            for attr in self.attrs[owner].values():
                if not (attr["valueVisible"] or attr["keyVisible"]):
                    continue
                p = rotate(
                    Point(attr["x"] - x0 / MIL, attr["y"] + y0 / MIL),
                    delta,
                    origin=(0, 0),
                )
                self.authorized.add(("ATTR", self._attr_ids[owner, attr["key"]]))
                attr.update(
                    x=p.x + x / MIL,
                    y=p.y - y / MIL,
                    angle=(attr["angle"] + delta) % 360,
                )
            c.update(x=x / MIL, y=-y / MIL, angle=a % 360)

    def flip(self, ref, *, movable):
        """Reflect a footprint about its local X axis, keeping its anchor and angle."""
        if ref not in movable or self.parts[ref][1]["locked"]:
            raise ValueError("Protected component")
        owner, c, _ = self.parts[ref]
        if any(
            b.get("locked") and b.get("layerId") in (3, 4)
            for b in self.attrs[owner].values()
        ):
            raise ValueError("Locked silk attribute")
        if self.attached(ref):
            raise ValueError("Remove incident tracks before flipping")
        self._invalidate_fills()
        for attr in self.attrs[owner].values():
            if attr.get("layerId") in (3, 4):
                self.authorized.add(("ATTR", self._attr_ids[owner, attr["key"]]))
                attr["layerId"] = 7 - attr["layerId"]
                if "mirror" in attr:
                    attr["mirror"] = not attr["mirror"]
                if attr["valueVisible"] or attr["keyVisible"]:
                    point = Point(attr["x"] - c["x"], attr["y"] - c["y"])
                    reflected = rotate(
                        scale(point, yfact=-1, origin=(0, 0)),
                        2 * c["angle"],
                        origin=(0, 0),
                    )
                    attr.update(
                        x=c["x"] + reflected.x,
                        y=c["y"] + reflected.y,
                        angle=(2 * c["angle"] - attr["angle"]) % 360,
                    )
        c["layerId"] = 3 - c["layerId"]

    def attached(self, ref):
        pads = self.pads(ref)
        found = set()
        for h, r in self.doc:
            kind = h["type"]
            if kind == "VIA":
                g = Point(r["centerX"] * MIL, -r["centerY"] * MIL).buffer(
                    r["viaDiameter"] * MIL / 2
                )
            elif kind in ("ARC", "LINE") and r["layerId"] in self.layers:
                g = LineString(route_points(r)).buffer(r["width"] * MIL / 2)
            else:
                continue
            if any(
                any(
                    (kind == "VIA" or r["layerId"] == layer)
                    and p.land(layer).intersects(g)
                    for layer in p.layers
                )
                for p in pads
            ):
                found.add(h["id"])
        return found

    def relocate(self, ref, pose, *, movable):
        self.place({ref: pose}, movable=movable, local=True)

    def reconnected(self, ref, pose, *, movable, allowed_nets, primitives) -> Design:
        """Fork, move and stretch explicitly approved pad-center lines, in mm.

        Only one endpoint per straight line may touch the part. Refuse arcs,
        vias, ambiguous contacts and changes to the set of incident routes.
        The caller must check other clearances and connectivity after repour.
        """
        ids = set(primitives)
        if not ids or self.attached(ref) != ids:
            raise ValueError("Approve exactly the incident routing")
        layers = _layers(self.doc, "LAYER")
        owner, part, _ = self.parts[ref]
        touched = {part["layerId"]}
        touched.update(
            row.get("layerId")
            for row in self.attrs[owner].values()
            if row["valueVisible"] or row["keyVisible"]
        )
        pads = self.pads(ref)
        trial = self.fork()
        lines = []
        for h, r in trial.doc:
            if h.get("id") not in ids:
                continue
            if h["type"] != "LINE":
                raise ValueError(
                    "Expected straight lines without incident arcs or vias"
                )
            layer = r["layerId"]
            touched.add(layer)
            points = route_points(r)
            shape = LineString(points).buffer(r["width"] * MIL / 2)
            contacts = [
                p for p in pads if layer in p.layers and p.land(layer).intersects(shape)
            ]
            if len(contacts) != 1 or contacts[0].net != r["netName"]:
                raise ValueError("Ambiguous or wrong-net pad contact")
            pad = contacts[0]
            ends = [
                key
                for key, point in zip(("start", "end"), points, strict=True)
                if math.dist(point, pad.center) <= 1e-6
            ]
            if len(ends) != 1:
                raise ValueError("Expected one pad center endpoint per line")
            lines.append((r, ends[0], pad.pin))
        if any(
            layers.get(n, {}).get("locked") or layers.get(n, {}).get("use") is False
            for n in touched
        ):
            raise ValueError("Locked or disabled layer")
        rows = [(h, r) for h, r in trial.doc if h["type"] != "POURED"]
        trial.remove_routes(ids, allowed_nets=set(allowed_nets))
        trial.relocate(ref, pose, movable=movable)
        for row, key, pin in lines:
            x, y = trial.pad(ref, pin).center
            row[key + "X"], row[key + "Y"] = x / MIL, -y / MIL
            if math.dist(*route_points(row)) < 1e-9:
                raise ValueError("Empty reconnected segment")
        trial.doc[:] = rows
        if trial.attached(ref) != ids:
            raise ValueError("Move changes incident routing")
        return trial

    def keepouts(self):
        """Return (owner, layer, prohibited kinds, polygon) in board coordinates."""
        return [row[1:] for row in self._keepout_rows()]

    def via_keepouts(self, *, clearance=0.0):
        """Find via envelope contacts with saved VIA prohibitions, in mm.

        Call on the candidate before handing it to the host. Some host versions
        drop VIA from region readback. An empty list only covers existing rules.
        A tangency counts as a hit. Through vias use the full outer diameter.
        """
        finite(clearance)
        if clearance < 0:
            raise ValueError("Negative via clearance")
        vias = []
        for h, r in records(self.doc, "VIA"):
            uid = h["id"]
            through_span(r, self.layers, uid)
            x, y = r["centerX"] * MIL, -r["centerY"] * MIL
            radius = r["viaDiameter"] * MIL / 2
            finite(x, y, radius)
            if not 0 < r["holeDiameter"] < r["viaDiameter"]:
                raise ValueError(f"Invalid via dimensions {uid}")
            vias.append((uid, r["netName"], Point(x, y), radius))
        hits = []
        for region, owner, layer, kinds, polygon in self._keepout_rows():
            if "VIA" not in kinds and 3 not in kinds:
                continue
            for uid, net, center, radius in vias:
                gap = max(0.0, polygon.distance(center) - radius)
                if gap <= clearance + 1e-9:
                    hits.append(
                        {
                            "id": region,
                            "owner": owner,
                            "layer": layer,
                            "via": uid,
                            "net": net,
                            "center_mm": (center.x, center.y),
                            "distance_mm": gap,
                        }
                    )
        return hits

    def _keepout_rows(self):
        regions = []
        for owner, doc in [
            (None, self.doc),
            *((name, part[2]) for name, part in self.parts.items()),
        ]:
            for h, r in records(doc, "REGION"):
                if r["regionType"] != "PROHIBIT" or r["layerId"] not in (
                    *self.layers,
                    12,
                ):
                    raise ValueError("Unsupported region")
                geometry = Polygon()
                for path in r["path"]:
                    polygon = Polygon(path_points(path))
                    if not polygon.is_valid:
                        raise ValueError("Invalid keepout")
                    geometry = geometry.symmetric_difference(polygon)
                if geometry.is_empty:
                    raise ValueError("Empty keepout")
                layers = self.layers if r["layerId"] == 12 else (r["layerId"],)
                if owner is not None:
                    if self.parts[owner][1]["layerId"] == 2:
                        geometry = scale(geometry, yfact=-1, origin=(0, 0))
                        layers = tuple(
                            self.layers[-1 - self.layers.index(layer)]
                            for layer in layers
                        )
                    x, y, a = self.pose(owner)
                    geometry = translate(rotate(geometry, -a, origin=(0, 0)), x, y)
                regions.extend(
                    (h["id"], owner, layer, frozenset(r["prohibitType"]), geometry)
                    for layer in layers
                )
        return regions

    def pad(self, ref: str, pin: str) -> Pad:
        """Resolve the current physical pad. Never pick a stacked pad arbitrarily."""
        if ref not in self.parts:
            raise ValueError(f"Unknown component {ref}")
        matches = [p for p in self.pads(ref) if p.pin == pin]
        if len(matches) != 1:
            raise ValueError(f"Expected one pad {ref}.{pin}, found {len(matches)}")
        return matches[0]

    def pose_for_pad(self, ref, pin, target, angle):
        """Return a pose putting a physical pad at target without moving anything."""
        x, y, current = self.pose(ref)
        u, v = target
        finite(u, v, angle)
        dx, dy = self.pad(ref, pin).center
        offset = rotate(Point(dx - x, dy - y), current - angle, origin=(0, 0))
        return u - offset.x, v - offset.y, angle % 360

    def silkscreen(
        self,
        primitive_id,
        position=None,
        *,
        angle=None,
        height=None,
        stroke=None,
        font_family=None,
        bold=None,
        mirror=None,
    ):
        """Position an existing board STRING or visible ATTR, preserving omitted fields."""
        matches = [
            (h, r)
            for h, r in self.doc
            if h.get("id") == primitive_id
            and h["type"] in ("STRING", "ATTR")
            and (h["type"] == "STRING" or r["keyVisible"] or r["valueVisible"])
        ]
        if (
            len(matches) != 1
            or matches[0][1]["layerId"] not in (3, 4)
            or matches[0][1]["locked"]
        ):
            raise ValueError("Expected one unlocked visible silk item")
        changes = {}
        if position is not None:
            x, y = position
            finite(x, y)
            changes.update(x=x / MIL, y=-y / MIL)
        if font_family is not None:
            if (
                not isinstance(font_family, str)
                or not font_family.strip()
                or not font_family.isprintable()
            ):
                raise ValueError("Invalid font family")
            changes["fontFamily"] = font_family
        if mirror is not None:
            if type(mirror) is not bool or matches[0][0]["type"] != "STRING":
                raise ValueError("Expected a boolean mirror flag for a board STRING")
            changes["mirror"] = mirror
        if bold is not None:
            if type(bold) is not bool:
                raise ValueError("Expected boolean bold")
            changes["bold"] = int(bold)
        if angle is not None:
            finite(angle)
            changes["angle"] = angle % 360
        for key, size in (("fontSize", height), ("strokeWidth", stroke)):
            if size is not None:
                finite(size)
                if size <= 0:
                    raise ValueError("Invalid silk size")
                changes[key] = size / MIL
        header, record = matches[0]
        if any(
            head["id"] == record.get("parentId") and component["locked"]
            for head, component in records(self.doc, "COMPONENT")
        ):
            raise ValueError("Locked component")
        record.update(changes)
        self.authorized.add((header["type"], primitive_id))

    def pads(self, only_ref=None):
        if any(
            r.get("plated") is not False
            or r.get("netName")
            or r["layerId"] != 12
            or not r.get("hole")
            for _, r in records(self.doc, "PAD")
        ):
            raise ValueError("Unsupported standalone pad")
        result = []
        mask_enabled = any(
            row.get("use")
            and row.get("layerType") in {"TOP_SOLDER_MASK", "BOT_SOLDER_MASK"}
            for _, row in records(self.doc, "LAYER")
        )
        from .fab.paths import Pose

        rules = mask_rules(self.doc)
        for ref, (owner, c, lib) in self.parts.items():
            if only_ref is not None and only_ref != ref:
                continue
            pose = Pose(*self.pose(ref), c["layerId"] == 2)
            for h, r in records(lib, "PAD"):
                if (
                    mask_enabled
                    and not {"topSolderExpansion", "bottomSolderExpansion"} <= r.keys()
                ):
                    raise ValueError(f"Missing solder expansion for {ref}.{r['num']}")
                net = self.nets[owner, r["num"], h["id"]]
                result.append(
                    physical_pad(ref, h["id"], net, r, pose, self.layers, rules)
                )
        if only_ref is None and len(result) != len(self.nets):
            raise ValueError("Pad map incomplete")
        return result

    def _add(self, kind, *, locked=False, **kwargs):
        name = f"em{self.ticket + 1}"
        if name in self.ids:
            raise ValueError("Generated ID collision")
        layers = self.layers
        if kind == "STRING":
            layers = (3, 4)
        elif kind == "REGION":
            layers = (*layers, 12)
        if (
            kwargs.get("layerId", 1) not in layers
            or "netName" in kwargs
            and kwargs["netName"] not in self.net_names
        ):
            raise ValueError("Unknown layer or net")
        self.ticket += 1
        if kind != "STRING":
            self._invalidate_fills()
        if kind == "POUR":
            self.needs_repour = True
        self.doc.append(
            (
                {"type": kind, "ticket": self.ticket, "id": name},
                dict(
                    groupId="",
                    locked=locked,
                    zIndex=self.ticket,
                    partitionId=None,
                    **kwargs,
                ),
            )
        )
        self.authorized.add((kind, name))
        self.ids.add(name)
        return name

    def resolve_trace(self, net, layer, width, points):
        """Accept mm points and ref.pin strings. Resolve all endpoints before editing."""
        finite(width)
        resolved = []
        for point in points:
            if isinstance(point, str):
                ref, _, pin = point.rpartition(".")
                pad = self.pad(ref, pin)
                if not pin or pad.net != net or layer not in pad.layers:
                    raise ValueError(f"Wrong net or layer for {point}")
                point = pad.center
            resolved.append(tuple(point))
        points = resolved
        if width <= 0 or len(points) < 2:
            raise ValueError("Invalid trace")
        for x, y in points:
            finite(x, y)
        if any(math.dist(a, b) < 1e-9 for a, b in pairwise(points)):
            raise ValueError("Empty segment")
        if any(f"em{self.ticket + i}" in self.ids for i in range(1, len(points))):
            raise ValueError("Generated ID collision")
        return points

    def trace(self, net, layer, width, points):
        points = self.resolve_trace(net, layer, width, points)
        ids = []
        for (x, y), (u, v) in pairwise(points):
            ids.append(
                self._add(
                    "LINE",
                    netName=net,
                    layerId=layer,
                    width=width / MIL,
                    startX=x / MIL,
                    startY=-y / MIL,
                    endX=u / MIL,
                    endY=-v / MIL,
                )
            )
        return ids

    def arc(self, net, layer, width, start, end, angle):
        finite(width, *start, *end, angle)
        if width <= 0 or not 0 < abs(angle) < 360 or start == end:
            raise ValueError("Invalid copper arc")
        spec = {
            "startX": start[0] / MIL,
            "startY": -start[1] / MIL,
            "endX": end[0] / MIL,
            "endY": -end[1] / MIL,
            "angle": angle,
            "arcType": "DOT",
        }
        route_points(spec)
        return self._add("ARC", netName=net, layerId=layer, width=width / MIL, **spec)

    def via(self, net, x, y, diameter, drill):
        finite(x, y, diameter, drill)
        if not 0 < drill < diameter:
            raise ValueError("Invalid drill")
        return self._add(
            "VIA",
            netName=net,
            centerX=x / MIL,
            centerY=-y / MIL,
            ruleName="",
            viaType="NORMAL",
            viaDiameter=diameter / MIL,
            holeDiameter=drill / MIL,
            topSolderExpansion=None,
            bottomSolderExpansion=None,
        )

    def add_silk_text(
        self,
        text,
        position,
        *,
        layer=3,
        height=1.0,
        stroke=0.13,
        angle=0,
        origin="CENTER_MIDDLE",
        font_family="default",
        mirror=None,
        font_path=None,
    ):
        """Add silk in mm. Built-in fonts retain the native layer-4 mirror default.

        An explicit monospaced TTF validates the text and sets family and
        weight without embedding a font. Its raw mirror defaults to false
        for Pro 4.1.128. Verify the physical reading side in the Gerber.
        """
        if mirror is not None and type(mirror) is not bool:
            raise ValueError("Expected a boolean mirror flag")
        if type(layer) is not int or layer not in (3, 4):
            raise ValueError("Expected a silkscreen layer")
        spec = _layers(self.doc, "LAYER").get(layer, {})
        if spec.get("locked") or spec.get("use") is False:
            raise ValueError("Locked or disabled silkscreen layer")
        if not isinstance(text, str) or not text.strip() or not text.isprintable():
            raise ValueError("Expected printable silk text")
        if font_path is None and font_family not in (
            "default",
            "default2",
            "Serif",
            "Sans Serif",
        ):
            raise ValueError("Supply font_path for a custom silk font")
        if origin not in {
            f"{x}_{y}"
            for x in ("LEFT", "CENTER", "RIGHT")
            for y in ("TOP", "MIDDLE", "BOTTOM")
        }:
            raise ValueError("Invalid silk origin")
        x, y = position
        if (
            any(type(v) not in (int, float) for v in (x, y, height, stroke, angle))
            or min(height, stroke) <= 0
        ):
            raise ValueError("Invalid silk dimensions")
        finite(x / MIL, y / MIL, height / MIL, stroke / MIL, angle)
        bold = False
        if font_path is not None:
            from .fab.typeface import silk_face, text_cache

            family, bold, _ = silk_face(font_path)
            if font_family not in ("default", family) or origin != "CENTER_MIDDLE":
                raise ValueError("Expected a matching centered custom silk font")
            text_cache(font_path, text, height / MIL)
            font_family = family
            if mirror is None:
                mirror = False
        return self._add(
            "STRING",
            layerId=layer,
            x=x / MIL,
            y=-y / MIL,
            text=text,
            origin=origin,
            fontFamily=font_family,
            fontSize=height / MIL,
            strokeWidth=stroke / MIL,
            bold=int(bold) if font_path is not None else bold,
            italic=False,
            angle=angle % 360,
            reverse=False,
            expansion=0,
            mirror=(layer == 4) if mirror is None else mirror,
            specialColor=None,
        )

    def pour(self, net, layer, points, name, order, fineness, *, keep_islands=False):
        if type(keep_islands) is not bool:
            raise ValueError("Invalid island policy")
        finite(fineness, order)
        if fineness <= 0:
            raise ValueError("Invalid pour fineness")
        return self._add(
            "POUR",
            netName=net,
            layerId=layer,
            width=0,
            name=name,
            order=order,
            path=native_loop(points),
            pourType={"pourType": "SOLID", "fineness": fineness / MIL},
            keepIsland=keep_islands,
        )

    def prohibit(self, layer, points, kinds, *, locked=False, name="", width=0.2 * MIL):
        """Add a board prohibition. Width is the positive Pro border width in mm."""
        if (
            type(locked) is not bool
            or not isinstance(name, str)
            or (name and not name.isprintable())
        ):
            raise ValueError("Invalid prohibition identity")
        if (
            type(width) not in (float, int)
            or width <= 0
            or not math.isfinite(width / MIL)
        ):
            raise ValueError("Expected positive prohibition width")
        kinds = list(kinds)
        if not kinds or not set(kinds) <= {
            "TRACK",
            "VIA",
            "COPPER",
            "FILL",
            "PLANE",
            "COMPONENT",
        }:
            raise ValueError("Unknown prohibition")
        return self._add(
            "REGION",
            layerId=layer,
            width=width / MIL,
            locked=locked,
            **({"name": name} if name else {}),
            prohibitType=kinds,
            path=native_loop(points),
            regionType="PROHIBIT",
        )

    def remove_areas(self, ids, *, allowed_nets, allowed_keepouts=()):
        """Delete exact unlocked board areas. Footprint rules stay local to their library."""
        ids = set(ids)
        targets = [(h, r) for h, r in self.doc if h.get("id") in ids]
        if (
            not ids
            or {h.get("id") for h, _ in targets} != ids
            or len(targets) != len(ids)
            or any(
                r.get("locked", True)
                or not (
                    h["type"] == "POUR"
                    and r["netName"] in allowed_nets
                    or h["type"] == "REGION"
                    and r["regionType"] == "PROHIBIT"
                    and h["id"] in allowed_keepouts
                )
                for h, r in targets
            )
        ):
            raise ValueError("Unknown, locked or protected area")
        self._invalidate_fills()
        self.authorized.update((h["type"], h["id"]) for h, r in targets)
        self.doc[:] = [(h, r) for h, r in self.doc if h.get("id") not in ids]

    def remove_routes(self, ids, *, allowed_nets):
        ids = set(ids)
        targets = [(h, r) for h, r in self.doc if h.get("id") in ids]
        if (
            not ids
            or {h.get("id") for h, _ in targets} != ids
            or len(targets) != len(ids)
            or any(
                h["type"] not in ("LINE", "ARC", "VIA")
                or h["type"] in ("LINE", "ARC")
                and r["layerId"] not in self.layers
                or r["locked"]
                or r["netName"] not in allowed_nets
                for h, r in targets
            )
        ):
            raise ValueError("Unknown, locked or protected primitive")
        self._invalidate_fills()
        self.authorized.update((h["type"], h["id"]) for h, r in targets)
        self.doc[:] = [(h, r) for h, r in self.doc if h.get("id") not in ids]


def poured_shapes(copper, *, fineness_mil=None):
    """Native PourFills paths use 0.01 inch units. Keep holes and nested islands."""
    from shapely import union_all

    by_id = {}
    for pour in copper:
        key = (pour["Layer"], pour["PourPrimitiveId"])
        if key in by_id or not pour["fills"]:
            raise ValueError("Ambiguous or empty poured object")
        geometries = []
        for fill in pour["fills"]:
            if fill["fill"] is False and fill["width"] > 0:
                for path in fill["path"]:
                    pts = [(x * 10, y * 10) for x, y in path_points(path)]
                    geometries.append(
                        LineString(pts).buffer(fill["width"] * 5 * MIL, quad_segs=32)
                    )
                continue
            if not fill["fill"] or fill["width"] != 0:
                raise ValueError("Unsupported hatched or stroked fill")
            shape = Polygon()
            for path in fill["path"]:
                pts = [(x * 10, y * 10) for x, y in path_points(path)]
                if len(pts) < 4 or math.dist(pts[0], pts[-1]) > 1e-4:
                    raise ValueError("Open copper contour")
                pts[-1] = pts[0]
                poly = Polygon(pts)
                if not poly.is_valid:
                    raise ValueError("Invalid copper contour")
                shape = shape.symmetric_difference(poly)
            if shape.is_empty:
                raise ValueError("Empty contour set")
            # Pro emits the centre contour of the solid fill edge. Gerber draws
            # the edge with the pour fineness. Explicit strokes already have width.
            if fineness_mil is not None:
                width = fineness_mil[key] * MIL
                if not math.isfinite(width) or width <= 0:
                    raise ValueError("Missing or invalid solid pour fineness")
                shape = shape.buffer(width / 2, quad_segs=32)
            geometries.append(shape)
        by_id[key] = union_all(geometries)
    return by_id


def route_points(r):
    path = [r["startX"], r["startY"]]
    if "arcType" in r:
        if r["arcType"] != "DOT":
            raise ValueError("Unsupported centre arc")
        path += ["ARC", r["angle"]]
    else:
        path += ["L"]
    return path_points(path + [r["endX"], r["endY"]])


def arc_length(r):
    route_points(r)
    theta = abs(math.radians(r["angle"]))
    return (
        MIL
        * math.hypot(r["endX"] - r["startX"], r["endY"] - r["startY"])
        * theta
        / (2 * math.sin(theta / 2))
    )
