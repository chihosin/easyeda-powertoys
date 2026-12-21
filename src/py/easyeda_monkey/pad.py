# Public model and bounds adapted from KiCad Monkey kicad_pad, kicad_base,
# kicad_pcb_other, kicad_pcb_routing and kicad_padstack
# c85d679c8de4bbba2abe9d966185f7d45cc93556, copyright 2026 Wavenumber LLC,
# MIT license (see LICENSE).
"""Pad coordinates in mm, Y down. Positions are local, angles are board angles."""

# Public annotations preserve KiCad Monkey inspect.signature output.
# ruff: noqa: UP006, UP035, UP037, UP045
from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, List, Optional, Tuple

from .easyeda_design import SourceLocation
from .eprj3 import Atom
from .fab.paths import MIL, PlacedPad, Pose, expansion_mil
from .pcb_graphics import BoundingBox, FillType
from .pcb_objects import NetRef

if TYPE_CHECKING:
    from shapely.geometry.base import BaseGeometry

    from .easyeda_pcb import EasyEDAPcb
    from .footprint import Footprint
    from .graphic_svg import SvgRenderContext


class PadType(Enum):
    THRU_HOLE = "thru_hole"
    SMD = "smd"
    CONNECT = "connect"
    NP_THRU_HOLE = "np_thru_hole"
    NON_COMPONENT = "non_component"


class PadShape(Enum):
    CIRCLE = "circle"
    RECT = "rect"
    OVAL = "oval"
    TRAPEZOID = "trapezoid"
    ROUNDRECT = "roundrect"
    CUSTOM = "custom"


@dataclass
class PadCustomPrimitive:
    primitive_type: str
    points: list[tuple[float, float]] = field(default_factory=list)
    width: float | None = None
    fill: FillType | None = None
    _raw_sexp: list | None = field(default=None, repr=False)
    unsupported_point_kinds: tuple[str, ...] = ()
    _unknown_sexp: list[object] = field(
        default_factory=list, repr=False, compare=False, kw_only=True
    )


@dataclass
class PadCustomOptions:
    """Custom pad options block: (options (clearance ...) (anchor ...))."""

    clearance: Optional[str] = None
    anchor: Optional[str] = None
    _unknown_sexp: List[Any] = field(
        default_factory=list, repr=False, compare=False, kw_only=True
    )


@dataclass
class TeardropParameters:
    """Per-pad/per-via teardrop parameters block.

    Mirrors ``TEARDROP_PARAMETERS`` and ``PCB_IO_KICAD_SEXPR::formatTeardropParameters``
    (pcb_io_kicad_sexpr.cpp:781-799). Order of children on emit:
    best_length_ratio, max_length, best_width_ratio, max_width, curved_edges,
    filter_ratio, enabled, allow_two_segments, prefer_zone_connections, curve_points.
    """

    best_length_ratio: Optional[float] = None
    max_length: Optional[float] = None
    best_width_ratio: Optional[float] = None
    max_width: Optional[float] = None
    curved_edges: Optional[bool] = None
    filter_ratio: Optional[float] = None
    enabled: Optional[bool] = None
    allow_two_segments: Optional[bool] = None
    prefer_zone_connections: Optional[bool] = None
    curve_points: Optional[int] = field(default=None, kw_only=True)
    _unknown_sexp: List[Any] = field(
        default_factory=list, repr=False, compare=False, kw_only=True
    )


@dataclass(frozen=True)
class DrillLayerSpan:
    """Layer span attached to backdrill / tertiary drill definitions."""

    start: str = ""
    end: str = ""

    def __bool__(self) -> bool:
        return bool(self.start or self.end)


@dataclass(frozen=True)
class DrillProps:
    """Typed KiCad pad/via drill modifier."""

    size: Optional[float] = None
    layers: DrillLayerSpan = field(default_factory=DrillLayerSpan)
    _unknown_sexp: Tuple[Any, ...] = field(
        default=(), repr=False, compare=False, hash=False, kw_only=True
    )

    def __bool__(self) -> bool:
        return self.size is not None or bool(self.layers) or bool(self._unknown_sexp)


@dataclass(frozen=True)
class PostMachiningProps:
    """Typed KiCad pad/via post-machining definition."""

    mode: str = ""
    size: Optional[float] = None
    depth: Optional[float] = None
    angle: Optional[float] = None
    _unknown_sexp: Tuple[Any, ...] = field(
        default=(), repr=False, compare=False, hash=False, kw_only=True
    )

    def __bool__(self) -> bool:
        return bool(self.mode) or bool(self._unknown_sexp)


@dataclass(frozen=True)
class ZoneLayerConnections:
    """Explicit flashed-layer override set for PTH pads / vias."""

    forced_layers: Tuple[str, ...] = ()


@dataclass
class FrontBackOptBool:
    """Optional front/back bool pair, e.g. (tenting (front yes) (back no)) or (tenting none)."""

    front: Optional[bool] = None
    back: Optional[bool] = None
    _bare_form: Optional[Tuple[str, ...]] = field(
        default=None, repr=False, compare=False, kw_only=True
    )
    _unknown_sexp: List[Any] = field(
        default_factory=list, repr=False, compare=False, kw_only=True
    )


@dataclass
class PadstackLayer:
    layer: str
    shape: str | None = None
    size: tuple[float, float] | None = None
    offset: tuple[float, float] | None = None
    rect_delta: tuple[float, float] | None = None
    roundrect_rratio: float | None = None
    chamfer_ratio: float | None = None
    chamfer_corners: list[str] = field(default_factory=list)
    clearance: float | None = None
    thermal_bridge_width: float | None = None
    thermal_bridge_angle: float | None = None
    thermal_gap: float | None = None
    zone_connect: int | None = None
    custom_options: PadCustomOptions | None = None
    custom_primitives: list[PadCustomPrimitive] = field(default_factory=list)
    _unknown_sexp: list[Any] = field(
        default_factory=list, repr=False, compare=False, kw_only=True
    )


@dataclass
class Padstack:
    mode: str | None = None
    layers: list[PadstackLayer] = field(default_factory=list)
    _unknown_sexp: list[Any] = field(
        default_factory=list, repr=False, compare=False, kw_only=True
    )


@dataclass
class Pad:
    """Local position includes the side mirror. Rotate once by the footprint angle.

    The drill offset uses the same local axes. A quarter-turn slot reports its
    width and height along the pad axes. drill_angle preserves the source slot
    rotation in board coordinates. Native ellipses with unequal axes use CUSTOM
    and retain native_shape. Use land(layer) for their actual contour.
    """

    number: str
    pad_type: PadType
    shape: PadShape
    at_x: float
    at_y: float
    at_angle: float = 0.0
    size_x: float = 0.0
    size_y: float = 0.0
    drill: Optional[float] = None
    drill_oval: bool = False
    drill_width: Optional[float] = None
    drill_height: Optional[float] = None
    drill_offset_x: Optional[float] = None
    drill_offset_y: Optional[float] = None
    layers: List[str] = field(default_factory=list)
    net: NetRef = field(default_factory=NetRef)
    uuid: Optional[str] = None
    pinfunction: Optional[str] = None
    pintype: Optional[str] = None
    die_length: Optional[float] = None
    rect_delta_x: Optional[float] = None
    rect_delta_y: Optional[float] = None
    roundrect_rratio: Optional[float] = None
    chamfer_ratio: Optional[float] = None
    chamfer_corners: List[str] = field(default_factory=list)
    solder_mask_margin: Optional[float] = None
    solder_paste_margin: Optional[float] = None
    solder_paste_margin_ratio: Optional[float] = None
    clearance: Optional[float] = None
    thermal_bridge_width: Optional[float] = None
    thermal_bridge_angle: Optional[float] = None
    thermal_gap: Optional[float] = None
    teardrops: Optional[TeardropParameters] = None
    zone_connect: Optional[int] = None
    remove_unused_layers: Optional[bool] = None
    keep_end_layers: Optional[bool] = None
    backdrill: Optional[DrillProps] = None
    tertiary_drill: Optional[DrillProps] = None
    front_post_machining: Optional[PostMachiningProps] = None
    back_post_machining: Optional[PostMachiningProps] = None
    zone_layer_connections: Optional[ZoneLayerConnections] = None
    custom_options: Optional[PadCustomOptions] = None
    custom_primitives: List[PadCustomPrimitive] = field(default_factory=list)
    padstack: Padstack | None = None
    pad_property: Optional[str] = field(default=None, kw_only=True)
    tenting: Optional["FrontBackOptBool"] = field(default=None, kw_only=True)
    _drill_unknown: List[Any] = field(
        default_factory=list, repr=False, compare=False, kw_only=True
    )
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)
    _unknown_sexp: List[Any] = field(
        default_factory=list, repr=False, compare=False, kw_only=True
    )
    _raw_sexp: Optional[list] = field(default=None, repr=False)

    source: SourceLocation | None = field(default=None, init=False, compare=False)
    native_shape: str | None = field(default=None, init=False)
    native_radius: float | None = field(default=None, init=False)
    drill_angle: float | None = field(default=None, init=False)
    _physical: PlacedPad | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def to_svg(self, ctx: "SvgRenderContext | None" = None) -> List[str]:
        """Render the pad face at its local center, without subtracting the drill."""
        from .graphic_svg import pad_svg

        return pad_svg(self, ctx)

    def get_bounds(self) -> "BoundingBox":
        """Upstream local-center bounds. Use board_bounds for placed geometry."""
        w, h = self.size_x / 2, self.size_y / 2
        if self.shape == PadShape.CIRCLE:
            h = w
        elif self.shape == PadShape.OVAL:
            h = w = max(w, h)
        else:
            a = math.radians(-self.at_angle)
            c, s = math.cos(a), math.sin(a)

            def point(x, y):
                return self.at_x + (x * c - y * s), self.at_y + (x * s + y * c)

            if self.shape == PadShape.CUSTOM and self.custom_primitives:
                box = BoundingBox()
                for primitive in self.custom_primitives:
                    if primitive.primitive_type == "gr_poly":
                        half = (primitive.width or 0) / 2
                        for x, y in primitive.points:
                            u, v = point(x, y)
                            box.expand((u - half, v - half))
                            box.expand((u + half, v + half))
                if box.is_valid():
                    return box
            else:
                dx = dy = 0
                if self.shape == PadShape.TRAPEZOID:
                    dx = (self.rect_delta_x or 0) / 2
                    dy = (self.rect_delta_y or 0) / 2
                corners = (
                    (-w - dy, h + dx),
                    (w + dy, h - dx),
                    (w - dy, -h + dx),
                    (-w + dy, -h - dx),
                )
                return BoundingBox.from_points(point(x, y) for x, y in corners)
        return BoundingBox(self.at_x - w, self.at_y - h, self.at_x + w, self.at_y + h)

    @property
    def _placed(self) -> PlacedPad:
        if self._physical is None:
            raise ValueError("Physical geometry requires a pad on a board")
        return self._physical

    @property
    def center(self) -> tuple[float, float]:
        """Board coordinates of the pad anchor."""
        return self._placed.center

    @property
    def local_id(self) -> str | None:
        return self._placed.local_id

    @property
    def layer_ids(self) -> tuple[int, ...]:
        return self._placed.layers

    @property
    def copper(self) -> BaseGeometry:
        """Default land geometry before drilling."""
        return self._placed.copper

    @property
    def opening(self) -> BaseGeometry:
        """Legacy opening envelope. Use opening_on for individual mask faces."""
        return self._placed.opening

    def film_land(self, layer: int) -> BaseGeometry:
        """Projected pre-drill Pro 4.1.128 Gerber land. Validate against a real export."""
        return self._placed.film_land(layer)

    def film_opening_on(self, layer: int) -> BaseGeometry:
        """Projected Pro 4.1.128 solder mask opening for an outer layer."""
        return self._placed.film_opening_on(layer)

    def opening_on(self, layer: int) -> BaseGeometry:
        """Mask opening for a specific outer copper layer."""
        return self._placed.opening_on(layer)

    @property
    def hole(self) -> BaseGeometry:
        return self._placed.hole

    @property
    def plated(self) -> bool:
        return self._placed.plated

    def land(self, layer: int) -> BaseGeometry:
        """Layer-specific land geometry before drilling."""
        return self._placed.land(layer)

    @property
    def board_bounds(self) -> BoundingBox:
        """Envelope of placed lands and the drill, excluding mask and paste."""
        return BoundingBox(*self._placed.path_bounds())


def _shape(pad: Pad, spec: dict, pose: Pose) -> None:
    kind = spec["padType"]
    pad.native_shape = kind
    if kind == "POLYGON":
        if row_angle := pad._placed.row.get("padAngle", 0):
            raise ValueError(f"Unsupported polygon angle {row_angle} at {pad.source}")
        from .fab.paths import bounds, native_path

        path = native_path(spec["path"], pose)
        x, y, u, v = bounds([path])
        pad.size_x, pad.size_y = u - x, v - y
        if not any(p.angle for p in path):
            pad.custom_primitives.append(
                PadCustomPrimitive(
                    "gr_poly", [(p.x - pad.at_x, p.y - pad.at_y) for p in path]
                )
            )
        return
    pad.size_x, pad.size_y = spec["width"] * MIL, spec["height"] * MIL
    if min(pad.size_x, pad.size_y) <= 0:
        raise ValueError(f"Invalid pad size at {pad.source}")
    if kind == "RECT":
        radius = spec.get("radius") or 0
        if radius:
            if radius < 0:
                raise ValueError(f"Invalid corner radius at {pad.source}")
            pad.shape = PadShape.ROUNDRECT
            pad.native_radius = radius
            if 2 * radius <= min(spec["width"], spec["height"]):
                pad.roundrect_rratio = radius / min(spec["width"], spec["height"])
        else:
            pad.shape = PadShape.RECT
    elif kind in ("ROUND", "ELLIPSE"):
        if pad.size_x == pad.size_y:
            pad.shape = PadShape.CIRCLE
        elif kind == "ROUND":
            raise ValueError(f"Noncircular ROUND pad at {pad.source}")
    elif kind == "OVAL":
        pad.shape = PadShape.OVAL
    else:
        raise ValueError(f"Unsupported pad {kind} at {pad.source}")


def _drill(pad: Pad, row: dict, pose: Pose) -> None:
    hole = row.get("hole")
    if not hole or not (hole["width"] or hole["height"]):
        return
    if min(hole["width"], hole["height"]) <= 0 or hole["holeType"] not in (
        "SLOT",
        "ROUND",
    ):
        raise ValueError(f"Invalid pad drill at {pad.source}")
    if hole["holeType"] == "ROUND" and hole["width"] != hole["height"]:
        raise ValueError(f"Noncircular drill at {pad.source}")
    width, height = hole["width"] * MIL, hole["height"] * MIL
    angle = row.get("relativeAngle", 0)
    pad.pad_type = PadType.THRU_HOLE if pad.plated else PadType.NP_THRU_HOLE
    if hole["holeType"] == "SLOT":
        pad.drill_oval = True
        pad.drill_angle = pad.at_angle + pose.rotation(angle)
        if angle % 180 == 90:
            width, height = height, width
        pad.drill_width, pad.drill_height = width, height
    pad.drill = width
    dx, dy = row.get("padOffsetX", 0), row.get("padOffsetY", 0)
    if dx or dy:
        offset = pose.point(dx, dy)
        pad.drill_offset_x, pad.drill_offset_y = offset.x, offset.y


def bind_pad(
    pcb: EasyEDAPcb, fp: Footprint | None, atom: Atom, physical: PlacedPad
) -> Pad:
    """Attach one saved pad to one placement. A loose hole has no footprint."""
    from .footprint import _location

    row = atom.body
    pose = Pose(bottom=fp is not None and fp.layer == "B.Cu")
    local = pose.point(row["centerX"], row["centerY"])
    angle = (fp.at_angle if fp else 0) + pose.rotation(row.get("padAngle", 0))
    pad = Pad(
        physical.pin,
        PadType.SMD,
        PadShape.CUSTOM,
        local.x,
        local.y,
        angle,
        net=pcb._ref(physical.net),
    )
    pad.source = _location(fp, atom) if fp is not None else pcb._source(atom)
    pad._physical = physical
    _shape(pad, row["defaultPad"], pose)
    if physical._overrides:
        # Only explicitly overridden lands become rows. Preserve the physical
        # layer order and the same side mapping used by land(layer).
        pad.padstack = Padstack("custom")
        for layer in physical.layers:
            if layer not in physical._overrides:
                continue
            land = Pad(
                pad.number, pad.pad_type, PadShape.CUSTOM, local.x, local.y, angle
            )
            land.source, land._physical = pad.source, physical
            _shape(land, physical._overrides[layer], pose)
            pad.padstack.layers.append(
                PadstackLayer(
                    pcb.layer_name(layer),
                    land.shape.value,
                    (land.size_x, land.size_y),
                    roundrect_rratio=land.roundrect_rratio,
                    custom_primitives=land.custom_primitives,
                )
            )
    _drill(pad, row, pose)
    through = row["layerId"] == 12
    if through and pad.layer_ids == pcb.copper_layers:
        pad.layers = ["*.Cu"]
    else:
        pad.layers = [pcb.layer_name(i) for i in pad.layer_ids]
    masks = []
    for layer in pad.layer_ids:
        if layer not in (1, 2):
            continue
        mask = expansion_mil(row, pose, layer, pcb._solder_defaults)
        spec = physical._overrides.get(layer)
        limit = (
            min(spec["width"], spec["height"]) * MIL
            if spec and spec["padType"] != "POLYGON"
            else min(pad.size_x, pad.size_y)
        )
        if mask is None or limit + 2 * mask * MIL > 0:
            masks.append(pcb.layer_name(layer + 4))
        if not through:
            own_mask = expansion_mil(row, pose, layer, {})
            paste = expansion_mil(row, pose, layer, {}, film="PASTE")
            if own_mask is not None:
                pad.solder_mask_margin = own_mask * MIL
            if paste is not None:
                pad.solder_paste_margin = paste * MIL
            if paste is None or limit + 2 * paste * MIL > 0:
                masks.append(pcb.layer_name(layer + 6))
    pad.layers.extend(["*.Mask"] if through and len(masks) == 2 else masks)
    return pad
