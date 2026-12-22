"""Read-only 3D exports from FabView. Assembly coordinates are mm, Y up, bottom mask at Z=0."""

import json
import math
import re
from dataclasses import dataclass, fields
from itertools import pairwise

from shapely import LineString, Polygon, make_valid, set_precision, union_all
from shapely.geometry.polygon import orient

from ...assembly import apply_variant, read_assembly
from ...stackup import Stackup
from .. import FabView
from ..paths import MIL
from .models import components
from .step import write_step


@dataclass(frozen=True)
class Options:
    layer: str = "BOTTOM"
    thickness_mm: float = 0.035
    z_mm: float = 0.0
    arc_segments: int = 32
    copper_color: str = "#B87333"
    outline_color: str = "#FFFF00"
    board_cutout_color: str = "#FFFF00"
    outline_width_mm: float = 0.2
    include_copper: bool = True
    include_board_outline: bool = True
    include_board_cutouts: bool = True
    drill_hole_mode: str = "cut"
    max_boolean_drill_cuts: int = 128
    drill_hole_color: str = "#FFFFFF"
    drill_plated_hole_color: str = ""
    drill_non_plated_hole_color: str = ""
    drill_overlay_thickness_mm: float = 0.001
    drill_minimum_diameter_mm: float = 0.0
    drill_hole_shape: str = "solid"
    drill_plated_ring_shape: str = "annulus"
    drill_ring_width_mm: float = 0.1
    fuse_copper: bool = True
    drills: str = "cut"
    via_barrels: bool = False
    outer_copper: bool = True
    inner_copper: bool = False
    component_copper: bool = True
    board_copper: bool = True
    copper_polygons: bool = True
    silkscreen: bool = True
    designators: bool = False
    footprint_graphics: bool = True
    board_graphics: bool = True
    component_models: bool = True
    embedded_only: bool = False
    require_models: bool = False
    exclude_component_models: tuple = ()
    mask_color: str = "#126043"
    mask_opacity: float = 0.85
    step_schema: str = "ap242"
    compression: str = "plain"
    surface_mode: str = "texture"
    texture_ppm: float = 40.0
    texture_max_size: int = 4096
    metadata: str = "component"
    html_viewer: bool = False

    def __post_init__(self):
        for f in fields(self):
            v = getattr(self, f.name)
            if f.type is float:
                if (
                    type(v) not in (float, int)
                    or not math.isfinite(v)
                    or abs(v) > 1e6
                    or (f.name != "z_mm" and v < 0)
                ):
                    raise ValueError(f"Invalid {f.name}")
            elif f.type is tuple:
                if not isinstance(v, (list, tuple)) or any(
                    not isinstance(p, str) or not p for p in v
                ):
                    raise ValueError(f"Invalid {f.name}")
            elif type(v) is not f.type:
                raise ValueError(f"Invalid {f.name}")
            if (
                f.name.endswith("color")
                and not (v == "" and f.default == "")
                and not re.fullmatch("#[0-9a-fA-F]{6}", v)
            ):
                raise ValueError(f"Invalid {f.name}")
        if self.compression != "plain":
            raise ValueError("Draco compression is unavailable")
        if not (
            8 <= self.arc_segments <= 512
            and 0 <= self.mask_opacity <= 1
            and 25 / 25.4 <= self.texture_ppm <= 500
            and 16 <= self.texture_max_size <= 8192
            and self.max_boolean_drill_cuts >= 0
            and min(
                self.thickness_mm,
                self.outline_width_mm,
                self.drill_overlay_thickness_mm,
                self.drill_ring_width_mm,
            )
            >= 1e-5
            and self.step_schema in {"ap214", "ap242"}
            and self.metadata in {"component", "minimal"}
            and self.surface_mode in {"texture", "geometry"}
            and self.drills in {"cut", "none"}
            and self.drill_hole_mode in {"cut", "none", "overlay", "auto"}
            and self.drill_plated_ring_shape in {"annulus", "pad"}
            and self.drill_hole_shape in {"solid", "ring"}
        ):
            raise ValueError("Invalid 3D option")


@dataclass
class Layer:
    name: str
    color: str
    opacity: float
    polygons: list
    bottom: float
    top: float


def polygons(shape):
    if not shape.is_empty:
        if shape.geom_type == "Polygon":
            yield orient(shape)
        elif hasattr(shape, "geoms"):
            for g in shape.geoms:
                yield from polygons(g)


def extrude(poly, z0, z1):
    low = []
    high = []
    for edge in (poly.exterior, *poly.interiors):
        low.append([(x, y, z0) for x, y in list(edge.coords)[:-1]])
        high.append([(x, y, z1) for x, y in list(edge.coords)[:-1]])
    yield high
    yield [r[::-1] for r in low]
    for a, b in zip(low, high):
        for i in range(len(a)):
            yield [[a[i - 1], a[i], b[i], b[i - 1]]]


class Layout:
    def __init__(self, view, opt):
        self.view, self.opt = view, opt
        self.layers = []
        edge, *cuts = view.layers["BOARD_OUTLINE"]
        self.outer = Polygon(self.coords(edge.paths[0]))
        self.cutouts = union_all([Polygon(self.coords(item.paths[0])) for item in cuts])
        if (
            not self.outer.is_valid
            or not self.outer.covers(self.cutouts)
            and not self.cutouts.is_empty
        ):
            raise ValueError("Expected one valid board outline")
        self.board = self.outer - self.cutouts
        self.holes = [
            (i, self.geometry(i)) for k in ("DRILLS", "SLOTS") for i in view.layers[k]
        ]
        self.drills = union_all([g for _, g in self.holes])

    def coords(self, path):
        ox, oy = self.view.origin
        yield path[0].x - ox, oy - path[0].y
        for a, b in pairwise(path):
            if b.angle:
                x, y, r = b.arc(a)
                start = math.atan2(y - a.y, a.x - x)
                n = math.ceil(abs(b.angle) * self.opt.arc_segments / 360)
                for i in range(1, n):
                    angle = start + math.radians(b.angle) * i / n
                    yield x - ox + r * math.cos(angle), oy - y + r * math.sin(angle)
            yield b.x - ox, oy - b.y

    def geometry(self, item):
        if item.fill:
            g = Polygon()
            for path in item.paths:
                g = g.symmetric_difference(make_valid(Polygon(self.coords(path))))
            if item.width and item.kind != "cutout":
                g = g.buffer(item.width / 2, quad_segs=6)
            return g
        return union_all(
            [
                LineString(self.coords(path)).buffer(item.width / 2, quad_segs=6)
                for path in item.paths
            ]
        )

    def add(self, name, color, geom, z, thick, opacity=1.0):
        shapes = list(polygons(set_precision(geom, 1e-6)))
        if shapes:
            self.layers.append(Layer(name, color, opacity, shapes, z, z + thick))

    def copper(self, k):
        o = self.opt
        for item in self.view.layers[k]:
            if (item.kind != "pour" or o.copper_polygons) and (
                o.component_copper if "/" in item.source else o.board_copper
            ):
                yield self.geometry(item)

    def fixture(self):
        o = self.opt
        layer = o.layer.upper()
        layer = {"B.CU": "BOTTOM", "F.CU": "TOP", "1": "TOP", "2": "BOTTOM"}.get(
            layer, layer
        )
        if layer.isdecimal():
            layer = "INNER_" + layer
        if layer not in self.view.layers or not (
            layer in {"TOP", "BOTTOM"} or layer.startswith("INNER_")
        ):
            raise ValueError("Unknown copper layer")
        mode = o.drill_hole_mode
        if mode == "auto":
            mode = "cut" if len(self.holes) <= o.max_boolean_drill_cuts else "overlay"
        z, t = o.z_mm, o.thickness_mm
        if o.include_board_outline:
            w = o.outline_width_mm / 2
            self.add("Outline", o.outline_color, self.outer.boundary.buffer(w), z, t)
            if o.include_board_cutouts and not self.cutouts.is_empty:
                self.add(
                    "Cutouts",
                    o.board_cutout_color,
                    self.cutouts.boundary.buffer(w),
                    z,
                    t,
                )
        if o.include_copper:
            copper = list(self.copper(layer))
            holes = [
                (i, g)
                for i, g in self.holes
                if min(g.bounds[2] - g.bounds[0], g.bounds[3] - g.bounds[1])
                >= o.drill_minimum_diameter_mm
            ]
            surface = (
                self.board - union_all([g for i, g in holes])
                if mode == "cut"
                else self.board
            )
            if o.fuse_copper:
                self.add(layer, o.copper_color, union_all(copper) & surface, z, t)
            else:
                for n, item in enumerate(copper):
                    self.add(f"{layer}_{n}", o.copper_color, item & surface, z, t)
            if mode == "overlay":
                for plated, color in [
                    (True, o.drill_plated_hole_color),
                    (False, o.drill_non_plated_hole_color),
                ]:
                    marks = union_all([g for i, g in holes if i.plated == plated])
                    if o.drill_hole_shape == "ring":
                        if plated and o.drill_plated_ring_shape == "pad":
                            sources = {i.source for i, g in holes if i.plated}
                            pads = union_all(
                                [
                                    self.geometry(i)
                                    for i in self.view.layers[layer]
                                    if i.source in sources
                                    and i.kind in {"pad_land", "via_land"}
                                ]
                            )
                            marks = pads - marks
                        else:
                            marks = marks.buffer(o.drill_ring_width_mm) - marks
                    self.add(
                        "PTH" if plated else "NPTH",
                        color or o.drill_hole_color,
                        marks,
                        z + t,
                        o.drill_overlay_thickness_mm,
                    )
        return {"layer": layer, "drill_mode": mode, "z_mm": z, "thickness_mm": t}

    def assemble(self, stack, mask):
        o = self.opt
        height = sum(stack.copper_mm) + sum(stack.dielectric_mm) + sum(mask)
        cut = self.drills if o.drills == "cut" else Polygon()
        base = self.board - cut
        if o.via_barrels:
            if o.drills != "cut":
                raise ValueError("Via barrels require drilled holes")
            barrel = (
                union_all([g for i, g in self.holes if i.plated]).buffer(0.025) & base
            )
            self.add("Plating", "#BE8146", barrel, mask[1], height - sum(mask))
            base -= barrel
        self.add(
            "Board",
            "#A98D59",
            base,
            mask[1] + stack.copper_mm[-1],
            height - sum(mask) - stack.copper_mm[0] - stack.copper_mm[-1],
        )
        z = height - mask[0]
        for n, (id, t) in enumerate(zip(stack.layers, stack.copper_mm)):
            z -= t
            if o.outer_copper if id in {1, 2} else o.inner_copper:
                k = {1: "TOP", 2: "BOTTOM"}.get(id, f"INNER_{id}")
                self.add(
                    k, o.copper_color, union_all(list(self.copper(k))) & base, z, t
                )
            if n < len(stack.dielectric_mm):
                z -= stack.dielectric_mm[n]
        for side, prefix, t in [(0, "TOP", mask[0]), (1, "BOT", mask[1])]:
            opening = union_all(
                [self.geometry(i) for i in self.view.layers[prefix + "_SOLDER_MASK"]]
            )
            if t:
                self.add(
                    prefix + "_MASK",
                    o.mask_color,
                    self.board - cut - opening,
                    0 if side else height - t,
                    t,
                    o.mask_opacity,
                )
            if o.silkscreen:
                ink = [
                    self.geometry(i)
                    for i in self.view.layers[prefix + "_SILK"]
                    if (
                        o.designators
                        if i.kind == "text"
                        else o.footprint_graphics
                        if "/" in i.source
                        else o.board_graphics
                    )
                ]
                self.add(
                    prefix + "_SILK",
                    "#FDFBF1",
                    union_all(ink) & base,
                    -0.01 if side else height,
                    0.01,
                )
        return height


def export_model(project, kind, *, board=None, models=None, variant=None, options=None):
    """Return STEP or GLB bytes and a JSON-ready manifest from a saved board.

    Accept a Project, EasyEDAProject, EasyEDADesign or its EasyEDAPcb. The
    selection must match any explicit board UUID. Component OBJ assets require
    an exact model revision, digest and native transform in the local models map.
    Their calibrated scale, rotation_deg and offset_mm are applied in that order
    before the board-side transform. Missing assets omit the component mesh and
    retain its status in the manifest unless Options.require_models requests an
    error. A pcb-layer-step export contains no assembly models.
    """
    from .. import saved_board

    if kind not in {"step", "glb", "pcb-layer-step"}:
        raise ValueError("Invalid model type")
    project, board = saved_board(project, board)
    o = options or Options(designators=kind == "glb")
    view = FabView.from_project(project, board)
    layout = Layout(view, o)
    manifest = {
        "schema": "easyeda.solid.v1",
        "kind": kind,
        "sha256": project.digest,
        "board": project.board(board).uuid,
        "origin_mm": list(view.origin),
        "diagnostics": view.diagnostics,
        "holes": len(layout.holes),
        "arc_segments": o.arc_segments,
        "grid_mm": 1e-6,
        "slots": len(view.layers["SLOTS"]),
        "components": [],
    }
    groups = []
    if kind == "pcb-layer-step":
        manifest.update(layout.fixture())
    else:
        doc = project.board(board).pcb
        stack = Stackup.read([(a.header, a.body) for a in doc.atoms])
        phys = {
            json.loads(a.key[2])[1]: a.body["thickness"] * MIL
            for a in doc.of("LAYER_PHYS")
        }
        mask = [phys[5], phys[6]]
        if not all(math.isfinite(v) and v >= 0 for v in mask):
            raise ValueError("Invalid mask thickness")
        height = layout.assemble(stack, mask)
        parts = read_assembly(project, board) if doc.of("COMPONENT") else ()
        if variant is not None:
            parts = apply_variant(parts, variant)
        rows, groups = components(parts, height, models, o)
        manifest.update(
            components=rows,
            height_mm=height,
            variant=variant["name"] if variant else None,
            mask_mm=mask,
        )
    if not layout.layers:
        raise ValueError("Empty model")
    manifest["layers"] = [
        {
            "name": l.name,
            "bodies": len(l.polygons),
            "z_mm": [l.bottom, l.top],
            "area_mm2": sum(g.area for g in l.polygons),
        }
        for l in layout.layers
    ]
    if kind == "glb":
        from .glb import write_glb

        return write_glb(layout, groups, manifest), manifest
    manifest.update(step_schema=o.step_schema, backend="faceted-brep")
    bodies = [
        (l.name, l.color, l.opacity, [extrude(p, l.bottom, l.top) for p in l.polygons])
        for l in layout.layers
    ]
    return write_step(bodies + groups, o.step_schema), manifest
