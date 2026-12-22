# Options adapted from KiCad Monkey fab/_fab_micro_step.py,
# c85d679c8de4bbba2abe9d966185f7d45cc93556.
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""Convert EasyEDA analytic profiles, lands, strokes and drills to STEP bodies."""

import math
from collections import defaultdict
from dataclasses import dataclass, fields
from itertools import pairwise
from typing import Literal, TypeAlias

from ..stackup import Stackup
from . import FabView
from ._micro_step import (
    StepAnnulus,
    StepArcSegment,
    StepBody,
    StepDisk,
    StepExtrusionProfile,
    StepRing,
    StepSchema,
    build_micro_step,
)
from .films import drill
from .paths import bounds

DrillMode: TypeAlias = Literal["none", "overlay", "cut"]
OriginMode: TypeAlias = Literal["board_origin", "lower_left", "absolute"]
OutlineMode: TypeAlias = Literal["solid", "frame", "none"]
RgbColor: TypeAlias = tuple[float, float, float]
# Default CAD colors matching pcb-layer-step / mate conventions
COLOR_BOARD_SOLID: RgbColor = (0.16, 0.42, 0.22)
COLOR_BOARD_FRAME: RgbColor = (0.95, 0.85, 0.15)
COLOR_COPPER: RgbColor = (0.72, 0.45, 0.20)
COLOR_COPPER_PAD: RgbColor = (0.82, 0.56, 0.24)
COLOR_COPPER_VIA: RgbColor = (0.76, 0.48, 0.22)
COLOR_DRILL_PLATED: RgbColor = (0.88, 0.88, 0.90)
COLOR_DRILL_NPTH: RgbColor = (0.22, 0.22, 0.25)
COLOR_TEST_POINT: RgbColor = (0.95, 0.12, 0.12)


@dataclass(frozen=True, slots=True)
class FabMicroStepOptions:
    """Configuration for converting a ``FabView`` into a Micro-STEP model."""

    layer_key: str = "BOTTOM"
    schema: StepSchema = "ap242"
    origin_mode: OriginMode = "board_origin"
    outline_mode: OutlineMode = "solid"
    outline_frame_width_mm: float = 0.25
    include_cutouts: bool = True
    board_thickness_mm: float | None = None
    copper_thickness_mm: float = 0.035
    copper_z_mm: float | None = None
    pad_thickness_bias_mm: float = 0.010
    via_thickness_bias_mm: float = 0.006
    area_thickness_bias_mm: float = 0.003
    include_lands: bool = True
    include_strokes: bool = True
    include_areas: bool = True
    include_vias: bool = True
    include_designators: tuple[str, ...] = ()
    drill_mode: DrillMode = "overlay"
    drill_overlay_ring_width_mm: float = 0.08
    drill_overlay_thickness_mm: float = 0.06
    drill_overlay_shape: Literal["ring", "solid"] = "ring"
    drill_minimum_diameter_mm: float = 0.0
    drill_plated_color: RgbColor = COLOR_DRILL_PLATED
    drill_non_plated_color: RgbColor = COLOR_DRILL_NPTH
    fuse: bool = False
    highlight_test_points: bool = False
    highlight_designators: tuple[str, ...] = ()
    highlight_color: RgbColor = COLOR_TEST_POINT
    virtual_layers: tuple[str, ...] = ()
    virtual_layer_z_offset_mm: float = 0.05
    virtual_layer_thickness_mm: float = 0.035
    enable_instancing: bool = True
    min_instance_count: int = 2
    board_color: RgbColor | None = None
    copper_color: RgbColor = COLOR_COPPER
    pad_color: RgbColor = COLOR_COPPER_PAD
    via_color: RgbColor = COLOR_COPPER_VIA

    def __post_init__(self):
        if (
            self.schema not in ("ap242", "ap214")
            or self.origin_mode not in ("board_origin", "absolute", "lower_left")
            or self.outline_mode not in ("solid", "frame", "none")
            or self.drill_mode not in ("none", "overlay", "cut")
            or self.drill_overlay_shape not in ("solid", "ring")
        ):
            raise ValueError("Unsupported STEP model options")
        if (
            self.highlight_test_points
            or self.highlight_designators
            or self.include_designators
            or self.virtual_layers
        ):
            raise ValueError(
                "Designator filters, highlights and virtual layers require a separate drawing"
            )
        if type(self.min_instance_count) is not int or self.min_instance_count < 2:
            raise ValueError("Instances require a repeat count of at least two")
        for f in fields(self):
            v = getattr(self, f.name)
            if f.type is bool and type(v) is not bool:
                raise ValueError(f"Invalid option {f.name}")
            if v is None and f.default is None:
                continue
            if f.name.endswith("_mm") and (
                type(v) not in (int, float)
                or not math.isfinite(v)
                or (v < 0 and f.name != "copper_z_mm")
                or (v == 0 and f.name.endswith(("width_mm", "thickness_mm")))
            ):
                raise ValueError(f"Invalid dimension {f.name}")
            if f.name.endswith("_color") and (
                len(v) != 3 or not all(0 <= c <= 1 for c in v)
            ):
                raise ValueError(f"Invalid color {f.name}")


def _ring(path, origin):
    if math.dist(path[0][:2], path[-1][:2]) > 1e-6:
        raise ValueError("Open extrusion profile")
    x, y = origin
    points = []
    arcs = []
    for a, b in pairwise(path):
        points.append((a.x - x, y - a.y))
        arc = None
        if b.angle:
            cx, cy, _ = b.arc(a)
            arc = StepArcSegment((cx - x, y - cy), b.angle < 0, abs(b.angle) > 180)
        arcs.append(arc)
    return StepRing(tuple(points), tuple(arcs))


def _shapes(geometry):
    from .solid import polygons

    def ring(line):
        pts = tuple(line.coords)[:-1]
        return StepRing(pts, (None,) * len(pts))

    for poly in polygons(geometry):
        yield StepExtrusionProfile(
            ring(poly.exterior), tuple(map(ring, poly.interiors))
        )


def _stroke(path, width, origin):
    # A straight trace is an analytic capsule. The two semicircles start
    # at the ends of the long straight sides in this counterclockwise ring.
    a, b = path
    x0, y0 = a.x - origin[0], origin[1] - a.y
    x1, y1 = b.x - origin[0], origin[1] - b.y
    length = math.hypot(y1 - y0, x1 - x0)
    if length == 0:
        return StepDisk(x0, y0, width / 2)
    dx, dy = (y1 - y0) * width / (2 * length), (x0 - x1) * width / (2 * length)
    points = (
        (x0 + dx, y0 + dy),
        (x1 + dx, y1 + dy),
        (x1 - dx, y1 - dy),
        (x0 - dx, y0 - dy),
    )
    arcs = (
        None,
        StepArcSegment((x1, y1), False),
        None,
        StepArcSegment((x0, y0), False),
    )
    return StepExtrusionProfile(StepRing(points, arcs))


def model(view, rows, name, options):
    from shapely import union_all

    from .solid import Layout, Options

    o = (
        FabMicroStepOptions(**(options or {}))
        if options is None or isinstance(options, dict)
        else options
    )
    if not isinstance(o, FabMicroStepOptions):
        raise TypeError("Expected FabMicroStepOptions")
    key = o.layer_key.upper()
    key = {"F.CU": "TOP", "B.CU": "BOTTOM"}.get(key, key)
    if key not in ("TOP", "BOTTOM") or key not in view.layers:
        raise ValueError("Select top or bottom copper")
    origin = view.origin
    outline = [i.paths[0] for i in view.layers["BOARD_OUTLINE"]]
    if o.origin_mode == "lower_left":
        x, _, _, y = bounds(outline)
        origin = (x, y)
    elif o.origin_mode == "absolute":
        origin = (0, 0)
    layout = Layout(FabView(view.layers, origin), Options())
    solid = o.outline_mode == "solid"
    thickness = o.board_thickness_mm
    if solid and thickness is None:
        stack = Stackup.read(rows)
        thickness = sum(stack.copper_mm) + sum(stack.dielectric_mm)
    top = key == "TOP"
    z = o.copper_z_mm
    if z is None:
        z = (thickness if top else -o.copper_thickness_mm) if solid else 0.0
    end = z + o.copper_thickness_mm
    holes = [
        (i, g) for i, g in layout.holes if drill(i)[0] >= o.drill_minimum_diameter_mm
    ]
    cuts = union_all([g for _, g in holes]) if o.drill_mode == "cut" else None
    bodies = []
    if solid:
        if cuts is not None:
            shapes = tuple(
                _shapes((layout.board if o.include_cutouts else layout.outer) - cuts)
            )
        else:
            rings = (
                tuple(_ring(path, origin) for path in outline[1:])
                if o.include_cutouts
                else ()
            )
            shapes = (StepExtrusionProfile(_ring(outline[0], origin), rings),)
        bodies.append(
            StepBody("Board", o.board_color or COLOR_BOARD_SOLID, 0, thickness, shapes)
        )
    elif o.outline_mode == "frame":
        border = layout.board if o.include_cutouts else layout.outer
        shapes = tuple(_shapes(border.boundary.buffer(o.outline_frame_width_mm / 2)))
        bodies.append(
            StepBody("Outline", o.board_color or COLOR_BOARD_FRAME, z, end, shapes)
        )

    groups = defaultdict(list)
    merged = []
    for item in view.layers[key]:
        if item.kind == "pad_land":
            enabled, group = (
                o.include_lands,
                ("Pads", o.pad_color, o.pad_thickness_bias_mm),
            )
        elif item.kind == "via_land":
            enabled, group = (
                o.include_vias,
                ("Vias", o.via_color, o.via_thickness_bias_mm),
            )
        elif item.fill:
            enabled, group = (
                o.include_areas,
                ("Areas", o.copper_color, o.area_thickness_bias_mm),
            )
        else:
            enabled, group = o.include_strokes, ("Traces", o.copper_color, 0)
        if not enabled:
            continue
        if o.fuse or cuts is not None:
            geometry = layout.geometry(item)
            if cuts is not None:
                geometry = geometry - cuts
            if o.fuse:
                merged.append(geometry)
            else:
                groups[group].extend(_shapes(geometry))
        elif item.fill and not item.width and len(item.paths) == 1:
            groups[group].append(StepExtrusionProfile(_ring(item.paths[0], origin)))
        elif (
            not item.fill
            and len(item.paths) == 1
            and len(item.paths[0]) == 2
            and not item.paths[0][1].angle
        ):
            groups[group].append(_stroke(item.paths[0], item.width, origin))
        else:
            groups[group].extend(_shapes(layout.geometry(item)))
    if merged:
        groups["Copper", o.copper_color, 0].extend(_shapes(union_all(merged)))
    for (label, color, bias), shapes in groups.items():
        if shapes:
            low, high = (z, end + bias) if top or not solid else (z - bias, end)
            bodies.append(StepBody(label, color, low, high, tuple(shapes)))
    if o.drill_mode == "overlay":
        overlays = defaultdict(list)
        for item, geometry in holes:
            diameter, ends = drill(item)
            r = diameter / 2
            w = o.drill_overlay_ring_width_mm if o.drill_overlay_shape == "ring" else r
            if len(ends) == 1:
                x, y = ends[0]
                xy = (x - origin[0], origin[1] - y)
                shape = StepAnnulus(*xy, r, r - w) if w < r else StepDisk(*xy, r)
                overlays[item.plated].append(shape)
            else:
                overlay = geometry - geometry.buffer(-w) if w < r else geometry
                overlays[item.plated].extend(_shapes(overlay))
        for plated, shapes in overlays.items():
            color = o.drill_plated_color if plated else o.drill_non_plated_color
            t = o.drill_overlay_thickness_mm
            a, b = (end, end + t) if top or not solid else (z - t, z)
            bodies.append(
                StepBody("PTH" if plated else "NPTH", color, a, b, tuple(shapes))
            )
    if not bodies:
        raise ValueError("No STEP bodies selected")
    return build_micro_step(
        model_name=name,
        bodies=bodies,
        schema=o.schema,
        enable_instancing=o.enable_instancing,
        min_instance_count=o.min_instance_count,
    )
