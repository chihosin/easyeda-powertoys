# Adapted from kicad_base, kicad_pcb_other, kicad_pcb_routing and kicad_pcb_zone
# KiCad Monkey c85d679c8de4bbba2abe9d966185f7d45cc93556
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""Board objects. All public positions are in millimetres with Y down."""

# Public type spelling follows the reference inspect.signature contract.
# ruff: noqa: UP006, UP035, UP037, UP045
from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import MISSING, dataclass, field, fields
from enum import Enum
from itertools import pairwise
from types import MappingProxyType
from typing import TYPE_CHECKING, List, Optional, Tuple

from .easyeda_design import SourceLocation
from .pcb_graphics import BoundingBox, GrArc, Stroke

if TYPE_CHECKING:
    from .design import Design
    from .graphic_svg import SvgRenderContext
    from .pad import (
        DrillProps,
        FrontBackOptBool,
        PostMachiningProps,
        TeardropParameters,
        ZoneLayerConnections,
    )


class LayerType(Enum):
    SIGNAL = "signal"
    POWER = "power"
    MIXED = "mixed"
    JUMPER = "jumper"
    AUXILIARY = "auxiliary"
    FRONT = "front"
    BACK = "back"
    USER = "user"


@dataclass
class Layer:
    ordinal: int
    canonical_name: str
    layer_type: LayerType
    user_name: Optional[str] = None
    hidden: bool = False
    source: SourceLocation | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )


@dataclass
class Net:
    ordinal: int | None
    name: str
    source: SourceLocation | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )


@dataclass(frozen=True)
class NetTable:
    name_by_ordinal: Mapping[int, str]
    ordinal_by_name: Mapping[str, int] = field(init=False)

    def __post_init__(self) -> None:
        """Detach, normalize, and freeze both lookup directions."""
        names = {
            int(ordinal): str(name or "")
            for ordinal, name in self.name_by_ordinal.items()
        }
        ordinals = {name: ordinal for ordinal, name in names.items() if name}
        object.__setattr__(self, "name_by_ordinal", MappingProxyType(names))
        object.__setattr__(self, "ordinal_by_name", MappingProxyType(ordinals))

    @classmethod
    def from_name_by_ordinal(cls, name_by_ordinal: Mapping[int, str]) -> "NetTable":
        return cls(name_by_ordinal)

    def resolve(self, net_ref: Optional["NetRef"]) -> "NetRef":
        """Resolve a reference through this snapshot."""
        if net_ref is None:
            return NetRef()
        if (
            net_ref._owner is not None
            and self._owner is not None
            and net_ref._owner is not self._owner
        ):
            raise ValueError("Net reference belongs to another board")
        result = net_ref.resolve_name(self.name_by_ordinal).resolve_ordinal(
            self.ordinal_by_name
        )
        if result._owner is None and self._owner is not None:
            return NetRef(result.ordinal, result.name)._bound(self._owner)
        return result

    def name_of(self, net_ref: Optional["NetRef"]) -> str:
        """Return the resolved net name, or an empty string."""
        if net_ref is None:
            return ""
        if (
            net_ref._owner is not None
            and self._owner is not None
            and net_ref._owner is not self._owner
        ):
            raise ValueError("Net reference belongs to another board")
        if net_ref.name:
            return str(net_ref.name)
        return (
            self.name_by_ordinal.get(int(net_ref.ordinal), "")
            if net_ref.ordinal is not None
            else ""
        )

    _owner: object | None = field(default=None, init=False, repr=False, compare=False)

    def _bound(self, owner):
        object.__setattr__(self, "_owner", owner)
        return self


@dataclass(frozen=True)
class NetRef:
    ordinal: Optional[int] = None
    name: str = ""

    def __bool__(self) -> bool:
        return self.ordinal is not None or bool(str(self.name or "").strip())

    def with_ordinal(self, ordinal: Optional[int]) -> "NetRef":
        return NetRef(ordinal=ordinal, name=self.name)._bound(self._owner)

    def with_name(self, name: str) -> "NetRef":
        return NetRef(ordinal=self.ordinal, name=str(name or ""))._bound(self._owner)

    def resolve_ordinal(self, ordinal_by_name: Mapping[str, int]) -> "NetRef":
        if self.ordinal is not None or not self.name:
            return self
        ordinal = ordinal_by_name.get(self.name)
        if ordinal is None:
            return self
        return self.with_ordinal(int(ordinal))

    def resolve_name(self, name_by_ordinal: Mapping[int, str]) -> "NetRef":
        if self.name or self.ordinal is None:
            return self
        name = name_by_ordinal.get(int(self.ordinal), "")
        if not name:
            return self
        return self.with_name(str(name))

    _owner: object | None = field(default=None, init=False, repr=False, compare=False)

    def _bound(self, owner):
        object.__setattr__(self, "_owner", owner)
        return self


@dataclass
class Segment:
    start_x: float
    start_y: float
    end_x: float
    end_y: float
    width: float
    layer: str
    net: NetRef = field(default_factory=NetRef)
    uuid: Optional[str] = None
    locked: bool = False
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)

    def to_svg(self, ctx: "SvgRenderContext | None" = None) -> List[str]:
        """Render a millimetre SVG fragment on visible layers."""
        from .graphic_svg import trace_svg

        return trace_svg(self, ctx)

    def get_bounds(self) -> "BoundingBox":
        """Get bounding box of this segment.."""

        hw = self.width / 2
        return BoundingBox(
            min_x=min(self.start_x, self.end_x) - hw,
            min_y=min(self.start_y, self.end_y) - hw,
            max_x=max(self.start_x, self.end_x) + hw,
            max_y=max(self.start_y, self.end_y) + hw,
        )

    _owner: object | None = field(default=None, init=False, repr=False, compare=False)
    source: SourceLocation | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )


@dataclass
class Via:
    at_x: float
    at_y: float
    size: float
    drill: float
    layers: List[str] = field(default_factory=list)
    free: bool = False
    tenting: Optional[FrontBackOptBool] = None
    covering: Optional[FrontBackOptBool] = None
    plugging: Optional[FrontBackOptBool] = None
    capping: Optional[bool] = None
    filling: Optional[bool] = None
    net: NetRef = field(default_factory=NetRef)
    backdrill: Optional[DrillProps] = None
    tertiary_drill: Optional[DrillProps] = None
    front_post_machining: Optional[PostMachiningProps] = None
    back_post_machining: Optional[PostMachiningProps] = None
    zone_layer_connections: Optional[ZoneLayerConnections] = None
    uuid: Optional[str] = None
    via_type: Optional[str] = None
    remove_unused_layers: Optional[bool] = None
    keep_end_layers: Optional[bool] = None
    start_end_only: Optional[bool] = None
    locked: bool = False
    teardrops: Optional["TeardropParameters"] = field(default=None, kw_only=True)
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)

    def to_svg(self, ctx: "SvgRenderContext | None" = None) -> List[str]:
        """Render a via face without subtracting the drill."""
        from .graphic_svg import via_svg

        return via_svg(self, ctx)

    def get_bounds(self) -> "BoundingBox":
        """Get bounding box of this via.."""

        r = self.size / 2
        return BoundingBox(
            min_x=self.at_x - r,
            min_y=self.at_y - r,
            max_x=self.at_x + r,
            max_y=self.at_y + r,
        )

    _owner: object | None = field(default=None, init=False, repr=False, compare=False)
    source: SourceLocation | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )


@dataclass
class Arc:
    start_x: float
    start_y: float
    mid_x: float
    mid_y: float
    end_x: float
    end_y: float
    width: float
    layer: str
    net: NetRef = field(default_factory=NetRef)
    uuid: Optional[str] = None
    locked: bool = field(default=False, kw_only=True)
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)
    _owner: object | None = field(default=None, init=False, repr=False, compare=False)
    source: SourceLocation | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )

    def to_svg(self, ctx: "SvgRenderContext | None" = None) -> List[str]:
        """Render a millimetre SVG fragment on visible layers."""
        from .graphic_svg import trace_svg

        return trace_svg(self, ctx, arc=True)

    def get_bounds(self) -> "BoundingBox":
        """Match the upstream stroke tessellation used in drawing reports."""
        from .graphic_svg import _route_arc_samples

        if self.width <= 0:
            return BoundingBox()
        return BoundingBox.from_points(
            _route_arc_samples(
                (self.start_x, self.start_y),
                (self.mid_x, self.mid_y),
                (self.end_x, self.end_y),
                self.width,
            )
        )

    def physical_bounds(self) -> BoundingBox:
        """Analytic stroke envelope, including full round end caps."""
        return GrArc(
            self.start_x,
            self.start_y,
            self.mid_x,
            self.mid_y,
            self.end_x,
            self.end_y,
            self.layer,
            Stroke(self.width),
        ).get_bounds()


@dataclass
class Keepout:
    tracks: str = "not_allowed"
    vias: str = "not_allowed"
    pads: str = "not_allowed"
    copperpour: str = "not_allowed"
    footprints: str = "not_allowed"


@dataclass
class ZonePolygon:
    points: List[Tuple[float, float]] = field(default_factory=list)
    pts_segments: list[list] = field(default_factory=list, kw_only=True)


@dataclass
class FilledPolygon:
    layer: str
    island: bool = False
    points: List[Tuple[float, float]] = field(default_factory=list)
    pts_segments: list[list] = field(default_factory=list, kw_only=True)


def _stitched_ring(polygon):
    """Encode holes as doubled horizontal cuts for the one-ring upstream API."""
    from shapely import LineString, get_parts
    from shapely.geometry.polygon import orient

    if not polygon.interiors:
        return list(polygon.exterior.coords)[:-1]
    poly = orient(polygon)
    edge = poly.exterior
    limit = poly.bounds[2] + 1
    cuts = []
    for ring in poly.interiors:
        pts = list(ring.coords)[:-1]
        start = max(range(len(pts)), key=lambda i: pts[i])
        x, y = pts[start]
        ray = LineString([(x, y), (limit, y)])
        hits = get_parts(edge.intersection(ray))
        point = min((v for hit in hits for v in hit.coords), key=lambda p: p[0])
        cuts.append((point, pts[start:] + pts[: start + 1]))
    # Merge at the containing edge in traversal order. A cut and its exact
    # reverse contribute zero area, including when crossing another cut.
    import math

    from shapely import line_locate_point, points

    locations = line_locate_point(edge, points([p for p, _ in cuts]))
    queue = sorted(zip(locations, cuts, strict=True), reverse=True)
    path = []
    distance = 0.0
    for a, b in pairwise(edge.coords):
        path.append(a)
        distance += math.dist(a, b)
        while queue and queue[-1][0] <= distance + 1e-10:
            _, (point, ring) = queue.pop()
            path.extend((point, *ring, point))
    if queue:
        raise ValueError("Could not join the fill contours")
    return path


def _actual_fill(layer, uid, rows, fineness):
    from .design import poured_shapes

    key = (layer, uid)
    fills = [
        {"path": f["path"], "fill": f["fill"], "width": f["strokeWidth"]} for f in rows
    ]
    solid = poured_shapes(
        [{"Layer": layer, "PourPrimitiveId": uid, "fills": fills}],
        fineness_mil={key: fineness},
    )[key]
    return [
        FilledPolygon(layer, points=_stitched_ring(g))
        for g in getattr(solid, "geoms", (solid,))
    ]


class PlacementSourceType(Enum):
    SHEETNAME = "sheetname"
    COMPONENT_CLASS = "component_class"
    GROUP_PLACEMENT = "group"


@dataclass
class ZonePlacementLink:
    uuid: str
    placement: Optional[bool] = None
    routing: Optional[bool] = None
    connected_routing: Optional[bool] = None
    other_items: Optional[bool] = None
    group_items: Optional[bool] = None
    locked_items: Optional[bool] = None
    anchor: Optional[str] = None


@dataclass
class ZonePlacement:
    enabled: bool = False
    source_type: PlacementSourceType = PlacementSourceType.SHEETNAME
    source: str = ""
    has_enabled: bool = field(default=True, kw_only=True)
    link: Optional[ZonePlacementLink] = field(default=None, kw_only=True)


@dataclass
class Zone:
    net: NetRef = field(default_factory=NetRef)
    has_explicit_net_name: bool = False
    layers: List[str] = field(default_factory=list)
    layers_plural: bool = False
    locked: bool = False
    uuid: Optional[str] = None
    name: Optional[str] = None
    hatch_style: str = "edge"
    hatch_pitch: float = 0.5
    priority: int = 0
    connect_pads_clearance: float = 0.5
    min_thickness: float = 0.25
    filled_areas_thickness: bool = False
    fill_enabled: bool = False
    thermal_gap: float = 0.5
    thermal_bridge_width: float = 0.5
    island_removal_mode: Optional[int] = None
    island_area_min: Optional[float] = None
    keepout: Optional[Keepout] = None
    placement: Optional[ZonePlacement] = None
    layer_properties: List[Tuple[str, Tuple[float, float]]] = field(
        default_factory=list
    )
    polygons: List[ZonePolygon] = field(default_factory=list)
    filled_polygons: List[FilledPolygon] = field(default_factory=list)
    connect_pads_mode: Optional[str] = field(default=None, kw_only=True)
    fill_mode: Optional[str] = field(default=None, kw_only=True)
    fill_smoothing: Optional[str] = field(default=None, kw_only=True)
    fill_smoothing_radius: Optional[float] = field(default=None, kw_only=True)
    hatch_thickness: Optional[float] = field(default=None, kw_only=True)
    hatch_gap: Optional[float] = field(default=None, kw_only=True)
    hatch_orientation: Optional[float] = field(default=None, kw_only=True)
    hatch_smoothing_level: Optional[int] = field(default=None, kw_only=True)
    hatch_smoothing_value: Optional[float] = field(default=None, kw_only=True)
    hatch_border_algorithm: Optional[str] = field(default=None, kw_only=True)
    hatch_min_hole_area: Optional[float] = field(default=None, kw_only=True)
    attr_teardrop_type: Optional[str] = field(default=None, kw_only=True)
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)

    @property
    def layer(self) -> str:
        """First layer name, or empty string. Back-compat shim for callers
        that treated zones as single-layer."""
        return self.layers[0] if self.layers else ""

    @layer.setter
    def layer(self, value: str) -> None:
        self.layers = [value] if value else []
        self.layers_plural = False

    _owner: object | None = field(default=None, init=False, repr=False, compare=False)
    source: SourceLocation | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )
    native_contours: list[FilledPolygon] = field(default_factory=list, kw_only=True)
    _saved_fill: tuple | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def _bind_fill(self, rows, fineness):
        self._saved_fill = (rows, fineness)
        del self.filled_polygons

    def __getattr__(self, name):
        if name != "filled_polygons" or self._saved_fill is None:
            raise AttributeError(name)
        self.filled_polygons = _actual_fill(self.layer, self.uuid, *self._saved_fill)
        return self.filled_polygons

    fill_strokes: list[tuple[float, tuple]] = field(default_factory=list, kw_only=True)
    fill_state: str = field(default="absent", kw_only=True)
    prohibited: tuple[str, ...] = field(default=(), kw_only=True)

    def to_svg(self, ctx: "SvgRenderContext | None" = None) -> List[str]:
        """Render only the effective fill polygons, never the pour outline."""
        from .graphic_svg import zone_svg

        return zone_svg(self, ctx)

    def get_bounds(self) -> "BoundingBox":
        return BoundingBox.from_points(
            p
            for polygon in (
                *self.polygons,
                *(self.native_contours if self._saved_fill else self.filled_polygons),
            )
            for p in polygon.points
        )


def _require_defaults(obj, mapped):
    """Reject optional settings without a verified native representation."""
    for option in fields(obj):
        if not option.init or option.name in mapped or option.name == "net":
            continue
        if option.default_factory is not MISSING:
            default = option.default_factory()
        elif option.default is not MISSING:
            default = option.default
        else:
            continue
        if getattr(obj, option.name) != default:
            raise ValueError(f"Unsupported {type(obj).__name__}.{option.name}")


def _prohibitions(keepout: Keepout) -> list[str]:
    kinds = []
    for name, native in (
        ("tracks", "TRACK"),
        ("vias", "VIA"),
        ("pads", "PAD"),
        ("copperpour", "COPPER"),
        ("footprints", "COMPONENT"),
    ):
        policy = getattr(keepout, name)
        if policy == "not_allowed":
            if native == "PAD":
                raise ValueError("Unsupported native pad prohibition")
            kinds.append(native)
        elif policy != "allowed":
            raise ValueError(f"Invalid keepout policy for {name}")
    return kinds


def append_primitive(
    design: Design,
    obj: Segment | Arc | Via | Zone,
    *,
    net: str,
    layer_id: Callable[[str], int],
) -> str:
    """Append one fresh primitive to a native plan and return its generated ID.

    The board resolves network ownership before conversion. A pour contributes
    a boundary only. Its solid fill is unavailable until a native repour.
    """
    if not isinstance(obj, (Segment, Arc, Via, Zone)):
        raise TypeError(f"Unsupported PCB object type: {type(obj).__name__}")
    keepout = obj.keepout if isinstance(obj, Zone) else None
    if keepout is not None:
        if net or (
            obj.net is not None and (obj.net.name or obj.net.ordinal not in (None, 0))
        ):
            raise ValueError("Keepout must not have a net")
    elif not isinstance(net, str) or not net.strip():
        raise ValueError("Missing net")

    if isinstance(obj, Via):
        _require_defaults(obj, {"layers"})
        span = tuple(layer_id(name) for name in obj.layers or ("F.Cu", "B.Cu"))
        if span != (design.layers[0], design.layers[-1]):
            raise ValueError("Unsupported via span")
        return design.via(net, obj.at_x, obj.at_y, obj.size, obj.drill)

    if isinstance(obj, Zone):
        if len(obj.layers) != 1 or len(obj.polygons) != 1:
            raise ValueError("Expected one zone layer and one polygon")
        polygon = obj.polygons[0]
        if polygon.pts_segments or len(polygon.points) < 3:
            raise ValueError("Expected a straight-sided zone boundary")
        layer = layer_id(obj.layer)
        if keepout is not None:
            _require_defaults(obj, {"layers", "polygons", "keepout", "locked", "name"})
            return design.prohibit(
                layer,
                polygon.points,
                _prohibitions(keepout),
                locked=obj.locked,
                name="" if obj.name is None else obj.name,
            )
        _require_defaults(
            obj, {"layers", "polygons", "name", "priority", "min_thickness"}
        )
        if obj.name is not None and not isinstance(obj.name, str):
            raise ValueError("Invalid zone name")
        if type(obj.priority) is not int or obj.priority < 0:
            raise ValueError("Invalid zone priority")
        return design.pour(
            net, layer, polygon.points, obj.name or "", obj.priority, obj.min_thickness
        )

    _require_defaults(obj, ())
    layer = layer_id(obj.layer)
    start = (obj.start_x, obj.start_y)
    end = (obj.end_x, obj.end_y)
    if isinstance(obj, Segment):
        return design.trace(net, layer, obj.width, [start, end])[0]
    # In board coordinates Y increases downwards. The signed turn between
    # the two chords is half the sweep, even for a non-bisecting mid point.
    mid = complex(obj.mid_x, obj.mid_y)
    turn = (mid - complex(*start)) * (complex(*end) - mid).conjugate()
    if not turn.imag:
        raise ValueError("Degenerate copper arc")
    angle = 2 * math.degrees(math.atan2(turn.imag, turn.real))
    return design.arc(net, layer, obj.width, start, end, angle)
