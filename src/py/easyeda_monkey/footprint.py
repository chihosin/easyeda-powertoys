# Adapted from KiCad Monkey kicad_footprint_transform, kicad_geometry,
# kicad_pcb_footprint, kicad_property, kicad_fp_* and kicad_pcb_other at
# c85d679c8de4bbba2abe9d966185f7d45cc93556.
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""Placed footprints and their local frames. Board coordinates are mm with Y down."""

# Public annotations preserve KiCad Monkey inspect.signature output.
# ruff: noqa: UP006, UP035, UP037, UP045
from __future__ import annotations

import math
from collections.abc import Iterator
from copy import copy
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, List, Optional, Tuple

from .board_artwork import Barcode, Constraint, Table
from .easyeda_design import SourceLocation
from .easyeda_schematic import _component_fields, _resolve, component_flag
from .eprj3 import Atom
from .fab.paths import MIL
from .footprint_metadata import (
    ExtrudedModel,
    FpEllipse,
    FpEllipseArc,
    Model,
    PadNameGroup,
)
from .object_collection import EasyEDAObjectCollection
from .pcb_graphics import (
    BoundingBox,
    FillType,
    GrArc,
    GrCircle,
    GrCurve,
    GrLine,
    GrPoly,
    GrRect,
    GrText,
    GrTextBox,
    _TextEffects,
    _TextFont,
    _TextStyle,
    graphics,
)
from .pcb_metadata import Dimension, EmbeddedFile, Group, Image
from .pcb_objects import Zone

if TYPE_CHECKING:
    from .easyeda_pcb import EasyEDAPcb
    from .graphic_svg import SvgRenderContext
    from .pad import Pad


FRONT_COPPER_LAYER = "F.Cu"


def rotate_point(
    x: float, y: float, angle_deg: float, cx: float = 0.0, cy: float = 0.0
) -> Tuple[float, float]:
    """Rotate a point around a center.

    Args:
        x, y: Point to rotate
        angle_deg: Rotation angle in degrees (positive = counter-clockwise in math coords)
        cx, cy: Center of rotation (default: origin)

    Returns:
        Rotated (x, y) coordinates

    Note:
        KiCad uses clockwise rotation convention (Y-axis points down in SVG).
        Caller should negate angle if needed for KiCad compatibility.
    """
    if angle_deg == 0.0:
        return (x, y)

    rad: float = math.radians(angle_deg)
    cos_a: float = math.cos(rad)
    sin_a: float = math.sin(rad)
    dx: float = x - cx
    dy: float = y - cy

    return (cx + dx * cos_a - dy * sin_a, cy + dx * sin_a + dy * cos_a)


@dataclass(frozen=True)
class FootprintTransform:
    """Footprint-frame to board-frame placement in millimetres and degrees.

    KiCad scales along local axes, rotates counterclockwise on screen, then
    translates. The footprint's layer and already mirrored children describe
    board side independently of this transform.
    """

    x_mm: float = 0.0
    y_mm: float = 0.0
    rotation_deg: float = 0.0
    scale_x: float = 1.0
    scale_y: float = 1.0

    def __post_init__(self) -> None:
        if not all(
            math.isfinite(value)
            for value in (
                self.x_mm,
                self.y_mm,
                self.rotation_deg,
                self.scale_x,
                self.scale_y,
            )
        ):
            raise ValueError("Footprint transform values must be finite")
        if self.scale_x <= 0 or self.scale_y <= 0:
            raise ValueError("Footprint transform scales must be positive")

    def map_vector(self, x_mm: float, y_mm: float) -> tuple[float, float]:
        """Apply scale and rotation to a footprint-local vector, with Y down."""
        angle = math.radians(self.rotation_deg)
        c = math.cos(angle)
        s = math.sin(angle)
        x = x_mm * self.scale_x
        y = y_mm * self.scale_y
        return x * c + y * s, -x * s + y * c

    def map_point(self, x_mm: float, y_mm: float) -> tuple[float, float]:
        """Map a footprint-local point to board millimetres, with Y down."""
        x, y = self.map_vector(x_mm, y_mm)
        return x + self.x_mm, y + self.y_mm

    def unmap_point(self, x_mm: float, y_mm: float) -> tuple[float, float]:
        """Map board millimetres back to the footprint-local frame, with Y down."""
        x = x_mm - self.x_mm
        y = y_mm - self.y_mm
        angle = math.radians(self.rotation_deg)
        c, s = math.cos(angle), math.sin(angle)
        return (x * c - y * s) / self.scale_x, (x * s + y * c) / self.scale_y

    @property
    def is_unit_scale(self) -> bool:
        """Return True when scale is effectively ``(1.0, 1.0)``."""
        return abs(self.scale_x - 1.0) <= 1e-9 and abs(self.scale_y - 1.0) <= 1e-9

    @property
    def is_uniform_scale(self) -> bool:
        """Return True when ``scale_x`` and ``scale_y`` agree within KiCad tolerance."""
        return abs(self.scale_x - self.scale_y) <= 1e-9 * max(
            abs(self.scale_x), abs(self.scale_y), 1.0
        )

    @property
    def linear_scale(self) -> float:
        """KiCad linear scale factor: ``scale_x`` if uniform, else ``(sx + sy) / 2``."""
        return (
            self.scale_x
            if self.is_uniform_scale
            else 0.5 * (self.scale_x + self.scale_y)
        )

    def conjugate_pad_scale(self, rel_orient_deg: float) -> tuple[float, float]:
        """Conjugate footprint scale into a pad's local frame (KiCad ``scaleInChildFrame``)."""
        sx = abs(self.scale_x)
        sy = abs(self.scale_y)
        if self.is_uniform_scale:
            return sx, sy
        rad = math.radians(rel_orient_deg)
        c = math.cos(rad)
        s = math.sin(rad)
        c2, s2 = c * c, s * s
        return sx * c2 + sy * s2, sx * s2 + sy * c2


@dataclass(frozen=True)
class FootprintPlacement:
    path: str = ""
    sheetname: str = ""
    sheetfile: str = ""

    def __bool__(self) -> bool:
        return bool(self.path or self.sheetname or self.sheetfile)


@dataclass(frozen=True)
class FootprintVariantField:
    name: str
    value: str


@dataclass
class FootprintVariant:
    name: str
    dnp: bool | None = None
    exclude_from_bom: bool | None = None
    exclude_from_pos_files: bool | None = None
    fields: list[FootprintVariantField] = field(default_factory=list)
    exclude_from_sim: bool | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class ComponentClassRef:
    """Static component-class membership carried on a footprint."""

    name: str = ""

    def __bool__(self) -> bool:
        return bool(self.name)


class _LocalGraphic:
    def to_svg(self, ctx: SvgRenderContext | None = None) -> list[str]:
        from .graphic_svg import SvgRenderContext, _fp_graphic, _point

        ctx = ctx or SvgRenderContext()
        return _fp_graphic(self, ctx, lambda x, y: _point(ctx, x, y))


@dataclass
class FpArc(_LocalGraphic, GrArc):
    layer: str = "F.SilkS"

    def get_bounds(self) -> "BoundingBox":
        if self.source is not None:
            return super().get_bounds()
        width = self.stroke.width if self.stroke else 0.12
        return BoundingBox.from_points((self.start, self.mid, self.end)).expand_by(
            width / 2
        )


@dataclass
class FpCircle(_LocalGraphic, GrCircle):
    layer: str = "F.SilkS"
    locked: bool = field(default=False, kw_only=True)

    @property
    def is_filled(self) -> bool:
        return self.fill in (FillType.SOLID, FillType.YES)


@dataclass
class FpRect(_LocalGraphic, GrRect):
    layer: str = "F.SilkS"

    @property
    def is_filled(self) -> bool:
        return self.fill in (FillType.SOLID, FillType.YES)


@dataclass
class FpLine(_LocalGraphic, GrLine):
    """Footprint-local line. The fifth positional argument is its layer."""

    angle: float = field(default=0.0, kw_only=True)
    layer: str = "F.SilkS"

    def get_bounds(self) -> "BoundingBox":
        width = self.stroke.width if self.stroke else 0.12
        return BoundingBox.from_points((self.start, self.end)).expand_by(width / 2)


@dataclass
class FpPoly(_LocalGraphic, GrPoly):
    """Footprint polygon. Saved compound shapes preserve native arc sweeps."""

    points: List[Tuple[float, float]] = field(default_factory=list)

    pts_segments: list = field(default_factory=list, kw_only=True)
    layer: str = "F.SilkS"
    layers: list[str] | None = field(default=None, kw_only=True)
    start_shape: object | None = field(default=None, kw_only=True)
    end_shape: object | None = field(default=None, kw_only=True)

    @property
    def is_filled(self) -> bool:
        return self.fill in (FillType.SOLID, FillType.YES)

    def get_bounds(self) -> "BoundingBox":
        if self.sweeps:
            return super().get_bounds()
        width = self.stroke.width if self.stroke else 0.12
        return BoundingBox.from_points(self.points).expand_by(width / 2)


@dataclass
class FpCurve(GrCurve):
    """A cubic Bezier in the footprint's local frame."""

    points: List[Tuple[float, float]] = field(default_factory=list)


@dataclass
class FpTextBox(GrTextBox):
    """Footprint text boxes take their extents from the polygon when present."""

    def get_bounds(self) -> "BoundingBox":
        if not self.polygon_points:
            return super().get_bounds()
        width = self.stroke.width if self.stroke else 0.12
        return BoundingBox.from_points(self.polygon_points).expand_by(width / 2)


def _text_effects(item, origin="CENTER_MIDDLE", italic=False):
    justify = [s.lower() for s in origin.split("_") if s not in ("MIDDLE", "CENTER")]
    if item.mirror:
        justify.append("mirror")
    return _TextEffects(
        _TextFont(
            None if item.font_family == "default" else item.font_family,
            item.font_size,
            item.font_size,
            item.stroke_width or None,
            item.bold,
            italic,
        ),
        justify or None,
        item.hide,
    )


def _text_bounds(item, text):
    font = item.effects.font if item.effects and item.effects.font else _TextFont()
    w = len(text or "X") * font.size_x * 0.7 / 2
    h = font.size_y / 2
    t = FootprintTransform(item.at_x, item.at_y, item.at_angle)
    return BoundingBox.from_points(t.map_point(x, y) for x in (-w, w) for y in (-h, h))


@dataclass(init=False)
class FpText(_TextStyle, GrText):
    """Local text, with KiCad alignment and Pro's native source placement."""

    text_type: str
    hide: bool
    unlocked: bool
    effects: _TextEffects
    render_cache: object | None
    render_cache_error: str | None

    def __init__(
        self,
        text_type: str,
        text: str,
        at_x: float,
        at_y: float,
        at_angle: float = 0.0,
        layer: str = "F.SilkS",
        knockout: bool = False,
        hide: bool = False,
        unlocked: bool = False,
        uuid: str | None = None,
        effects: _TextEffects | None = None,
        render_cache: object | None = None,
        render_cache_error: str | None = None,
        *,
        custom_properties: dict[str, str] | None = None,
        **native,
    ):
        super().__init__(
            text,
            at_x,
            at_y,
            at_angle,
            layer,
            knockout,
            uuid,
            custom_properties=custom_properties
            if custom_properties is not None
            else {},
            **native,
        )
        self.text_type = text_type
        self.hide = hide
        self.unlocked = unlocked
        self.effects = effects or _text_effects(self, self.origin, self.italic)
        self.render_cache = render_cache
        self.render_cache_error = render_cache_error

    def get_bounds(self) -> "BoundingBox":
        # Saved Pro labels retain actual stroke-based bounds, including their alignment.
        if self.source is not None:
            return super().get_bounds()
        return _text_bounds(self, self.text)


@dataclass
class Property(_TextStyle):
    name: str
    value: str
    at_x: float = 0.0
    at_y: float = 0.0
    at_angle: float = 0.0
    layer: str = "F.SilkS"
    hide: bool = False
    unlocked: bool = False
    uuid: str | None = None
    effects: _TextEffects | None = None
    render_cache: object | None = None
    render_cache_error: str | None = None
    knockout: bool = False
    graphical: bool = True
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)
    source: SourceLocation | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )
    raw_value: str | None = field(default=None, kw_only=True)
    font_size: float = field(default=1.27, kw_only=True)
    font_family: str = field(default="default", kw_only=True)
    bold: bool = field(default=False, kw_only=True)
    stroke_width: float = field(default=0.0, kw_only=True)
    mirror: bool = field(default=False, kw_only=True)

    def __post_init__(self):
        if isinstance(self.effects, bool):
            # The original Pro constructor accepted graphical in position ten.
            self.graphical, self.effects = self.effects, None
        if self.effects is None:
            self.effects = _text_effects(self)

    @property
    def is_mirrored(self) -> bool:
        return self.mirror or super().is_mirrored

    _owner: Footprint | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def __setattr__(self, key, value):
        fp = vars(self).get("_owner")
        if fp is not None:
            if key != "value":
                raise AttributeError(f"Unsupported bound property field {key}")
            if fp.get_property_object(self.name) is not self:
                raise ValueError(f"Detached property {self.name}")
            fp.upsert_property(self.name, value)
            return
        if key in vars(self) and self.effects is not None:
            if key == "font_size" and self.effects.font:
                self.effects.font.size_x = self.effects.font.size_y = value
            elif key == "mirror":
                justify = [s for s in self.effects.justify or () if s != "mirror"]
                if value:
                    justify.append("mirror")
                self.effects.justify = justify or None
        object.__setattr__(self, key, value)

    def get_bounds(self) -> "BoundingBox":
        """Upstream text estimate in local millimetres."""
        return _text_bounds(self, self.value)


_PCB_FOOTPRINT_OBJECT_LIST_NAMES: tuple[str, ...] = (
    "component_classes",
    "properties",
    "pads",
    "fp_texts",
    "fp_text_boxes",
    "fp_lines",
    "fp_arcs",
    "fp_circles",
    "fp_rects",
    "fp_polys",
    "fp_curves",
    "fp_ellipses",
    "fp_ellipse_arcs",
    "images",
    "tables",
    "barcodes",
    "dimensions",
    "zones",
    "groups",
    "constraints",
    "variants",
    "models",
    "extruded_models",
    "embedded_files",
    "net_tie_pad_groups",
    "jumper_pad_groups",
    "unknown_elements",
)

_PCB_FOOTPRINT_OBJECT_LIST_BY_CLASS_NAME: dict[str, str] = {
    "ComponentClassRef": "component_classes",
    "Property": "properties",
    "Pad": "pads",
    "FpText": "fp_texts",
    "FpTextBox": "fp_text_boxes",
    "FpLine": "fp_lines",
    "FpArc": "fp_arcs",
    "FpCircle": "fp_circles",
    "FpRect": "fp_rects",
    "FpPoly": "fp_polys",
    "FpCurve": "fp_curves",
    "FpEllipse": "fp_ellipses",
    "FpEllipseArc": "fp_ellipse_arcs",
    "Image": "images",
    "Table": "tables",
    "Barcode": "barcodes",
    "Dimension": "dimensions",
    "Zone": "zones",
    "Group": "groups",
    "Constraint": "constraints",
    "FootprintVariant": "variants",
    "Model": "models",
    "ExtrudedModel": "extruded_models",
    "EmbeddedFile": "embedded_files",
    "PadNameGroup": "net_tie_pad_groups",
    "UnknownElement": "unknown_elements",
}

_GRAPHICS = {
    "GrLine": "fp_lines",
    "GrCurve": "fp_curves",
    "GrArc": "fp_arcs",
    "GrRect": "fp_rects",
    "GrCircle": "fp_circles",
    "GrPoly": "fp_polys",
    "GrText": "fp_texts",
}
_PCB_FOOTPRINT_OBJECT_LIST_BY_CLASS_NAME.update(_GRAPHICS)


@dataclass
class Footprint:
    """Footprint (component) element embedded in a PCB."""

    library_link: str
    layer: str = FRONT_COPPER_LAYER
    at_x: float = 0.0
    at_y: float = 0.0
    at_angle: float = 0.0
    locked: bool = False
    placement: FootprintPlacement = field(default_factory=FootprintPlacement)
    uuid: Optional[str] = None
    descr: Optional[str] = None
    tags: Optional[str] = None
    attr: List[str] = field(default_factory=list, repr=False)
    component_classes: List[ComponentClassRef] = field(default_factory=list)
    properties: List[Property] = field(default_factory=list, repr=False)
    pads: List[Pad] = field(default_factory=list, repr=False)
    fp_lines: list[FpLine | GrLine] = field(default_factory=list, repr=False)
    fp_arcs: List[FpArc] = field(default_factory=list, repr=False)
    fp_circles: List[FpCircle] = field(default_factory=list, repr=False)
    fp_rects: List[FpRect] = field(default_factory=list, repr=False)
    fp_polys: list[FpPoly | GrPoly] = field(default_factory=list, repr=False)
    fp_curves: List[FpCurve] = field(default_factory=list)
    fp_ellipses: List[FpEllipse] = field(default_factory=list)
    fp_ellipse_arcs: List[FpEllipseArc] = field(default_factory=list)
    fp_texts: list[FpText | GrText] = field(default_factory=list, repr=False)
    fp_text_boxes: List[FpTextBox] = field(default_factory=list)
    images: List[Image] = field(default_factory=list)
    tables: List[Table] = field(default_factory=list)
    barcodes: List[Barcode] = field(default_factory=list)
    dimensions: List[Dimension] = field(default_factory=list)
    zones: List[Zone] = field(default_factory=list)
    groups: List[Group] = field(default_factory=list)
    constraints: List[Constraint] = field(default_factory=list)
    variants: List[FootprintVariant] = field(default_factory=list)
    models: List[Model] = field(default_factory=list)
    extruded_models: List[ExtrudedModel] = field(default_factory=list)
    embedded_fonts: bool = False
    embedded_files: List[EmbeddedFile] = field(default_factory=list)
    net_tie_pad_groups: List[PadNameGroup] = field(default_factory=list)
    duplicate_pad_numbers_are_jumpers: Optional[bool] = None
    jumper_pad_groups: List[PadNameGroup] = field(default_factory=list)
    solder_mask_margin: Optional[float] = None
    solder_paste_margin: Optional[float] = None
    solder_paste_margin_ratio: Optional[float] = None
    clearance: Optional[float] = None
    zone_connect: Optional[int] = None
    unknown_elements: list[object] = field(default_factory=list)
    height: Optional[float] = field(default=None, kw_only=True)
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)
    _transform_scale: tuple[float, float] | None = field(
        default=None, repr=False, kw_only=True
    )

    # Preserve opaque source metadata on detached objects passed by migration scripts.
    _has_embedded_files: bool = field(
        default=False, repr=False, compare=False, kw_only=True
    )
    _embedded_files_unknown: List[Any] = field(
        default_factory=list, repr=False, compare=False, kw_only=True
    )
    _unknown_atoms: List[Any] = field(
        default_factory=list, repr=False, compare=False, kw_only=True
    )
    _raw_sexp: Optional[list] = field(default=None, repr=False)
    source: SourceLocation | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )
    _pcb: EasyEDAPcb | None = field(default=None, init=False, repr=False, compare=False)
    _atom: Atom | None = field(default=None, init=False, repr=False, compare=False)

    def __setattr__(self, key, value):
        if key in {"at_x", "at_y", "at_angle", "layer"} and self._pcb is not None:
            self._pcb._set_pose_field(self, key, value)
            return
        object.__setattr__(self, key, value)

    def _sync_pose(self, body: dict, attrs: dict[str, dict]) -> None:
        """Project a validated native placement without changing saved atoms."""
        pose = {
            "at_x": body["x"] * MIL,
            "at_y": -body["y"] * MIL,
            "at_angle": body.get("angle", 0),
            "layer": self._pcb.layer_name(body["layerId"]),
        }
        # Compute the new geometry first, leaving existing handles intact.
        placed = copy(self)
        vars(placed).update(pose)
        children = {}
        if "pads" in vars(self):
            children["pads"] = self._pcb._pads_for(placed)
        if self.layer != placed.layer and "fp_lines" in vars(self):
            children.update(_graphics(placed))
        updates = []
        for name, items in children.items():
            for old, new in zip(vars(self)[name], items, strict=True):
                if old.source != new.source:
                    raise ValueError(f"Changed child identity in {name}")
                updates.append((old, new))
        self.properties, self.attr = _properties(
            self, placements=attrs, transform=placed.transform
        )
        vars(self).update(pose)
        for old, new in updates:
            vars(old).update(vars(new))

    def __getattr__(self, name: str):
        """Only bound footprints defer their native child collections."""
        if self._pcb is None:
            raise AttributeError(name)
        if name == "pads":
            self.pads = self._pcb._pads_for(self)
        elif name in ("properties", "attr"):
            self.properties, self.attr = _properties(self)
        elif name in _GRAPHICS.values():
            self.__dict__.update(_graphics(self))
        else:
            raise AttributeError(name)
        return vars(self)[name]

    def _require_standalone(self):
        if self._pcb is not None:
            raise TypeError("Editing a bound footprint requires a project transaction")

    @property
    def objects(self) -> EasyEDAObjectCollection[object]:
        return EasyEDAObjectCollection(self.iter_objects, owner=self)

    @property
    def has_native_transform(self) -> bool:
        """Whether this footprint has an explicit transform scale."""
        return self._transform_scale is not None

    @property
    def transform(self) -> FootprintTransform:
        """Effective transform. Legacy placement uses unit scale."""
        scale_x, scale_y = self._transform_scale or (1.0, 1.0)
        return FootprintTransform(self.at_x, self.at_y, self.at_angle, scale_x, scale_y)

    @transform.setter
    def transform(self, value: FootprintTransform) -> None:
        """Set the placement and scale of a standalone footprint."""
        self._require_standalone()
        self.at_x = value.x_mm
        self.at_y = value.y_mm
        self.at_angle = value.rotation_deg
        self._transform_scale = (value.scale_x, value.scale_y)

    @property
    def is_dnp(self) -> bool:
        return "dnp" in self.attr

    @property
    def is_excluded_from_bom(self) -> bool:
        return "exclude_from_bom" in self.attr

    @property
    def is_excluded_from_pos_files(self) -> bool:
        return "exclude_from_pos_files" in self.attr

    @property
    def is_excluded_from_sim(self) -> bool:
        return "exclude_from_sim" in self.attr

    @property
    def path(self) -> str:
        return self.placement.path

    @property
    def native_instance_id(self) -> str:
        """Pro Unique ID, without the display root of an absolute report path."""
        path = self.placement.path
        if path and self._pcb is not None and self._pcb._absolute_paths:
            if not path.startswith("/") or "/" in path[1:]:
                raise ValueError("Expected one absolute instance path component")
            return path[1:]
        return path

    @property
    def sheetname(self) -> str:
        return self.placement.sheetname

    @property
    def sheetfile(self) -> str:
        return self.placement.sheetfile

    def iter_objects(self) -> Iterator[object]:
        """Iterate over embedded-footprint-owned objects."""
        for list_name in _PCB_FOOTPRINT_OBJECT_LIST_NAMES:
            yield from getattr(self, list_name, ())

    def add_object(self, obj: object) -> object:
        """Add a typed object to the matching embedded-footprint-owned list."""
        self._require_standalone()
        list_name = _PCB_FOOTPRINT_OBJECT_LIST_BY_CLASS_NAME.get(type(obj).__name__)
        if list_name is None:
            raise TypeError(f"unsupported footprint object type: {type(obj).__name__}")
        getattr(self, list_name).append(obj)
        return obj

    def remove_object(self, obj: object) -> bool:
        """Remove an object by identity from its owning footprint list."""
        self._require_standalone()
        for list_name in _PCB_FOOTPRINT_OBJECT_LIST_NAMES:
            collection: list = getattr(self, list_name)
            for index, candidate in enumerate(collection):
                if candidate is obj:
                    del collection[index]
                    return True
        return False

    def get_property_object(self, name: str) -> Property | None:
        """Get a footprint property object by name."""
        name_text = str(name)
        for prop in self.properties:
            if prop.name == name_text:
                return prop
        return None

    def get_property(self, name: str) -> str | None:
        """Get a footprint property value by name."""
        # Filtering a board by reference must not load every device and pad definition.
        if (
            self._pcb is not None
            and name in ("Reference", "Designator")
            and "properties" not in vars(self)
        ):
            row = self._pcb._footprint_attrs[self.uuid].get("Designator")
            if row is not None:
                raw = row.body.get("value")
                if isinstance(raw, str) and not raw.startswith("={"):
                    return raw
        prop = self.get_property_object(name)
        return prop.value if prop is not None else None

    def get_property_value(self, name: str, default: str = "") -> str:
        """Get a footprint property value, returning default when absent."""
        value = self.get_property(name)
        return value if value is not None else default

    def set_property_value(
        self, name: str, value: str, *, create: bool = False
    ) -> bool:
        """Set a footprint property value. Returns True if updated or created."""
        if self._pcb is not None:
            if not create and self.get_property_object(name) is None:
                return False
            self.upsert_property(name, value)
            return True
        self._require_standalone()
        prop = self.get_property_object(name)
        if prop is not None:
            prop.value = value
            return True
        if create:
            self.upsert_property(name, value)
            return True
        return False

    def upsert_property(self, name: str, value: str) -> Property:
        """Create or update a footprint property and return the property object."""
        if self._pcb is not None:
            if not isinstance(value, str):
                raise TypeError("Expected a string property value")
            self._pcb.design._change_property(self, name, value)
            return self.get_property_object(name)
        self._require_standalone()
        prop = self.get_property_object(name)
        if prop is not None:
            prop.value = value
            return prop
        prop = Property(str(name), value)
        self.properties.append(prop)
        return prop

    def remove_property(self, name: str) -> bool:
        """Remove a footprint property by name."""
        if self._pcb is not None:
            if self.get_property_object(name) is None:
                return False
            self._pcb.design._change_property(self, name, None)
            return True
        self._require_standalone()
        name_text = str(name)
        for index, prop in enumerate(self.properties):
            if prop.name == name_text:
                del self.properties[index]
                return True
        return False

    def change_property(
        self, name: str, value: str, *, expected: str | None
    ) -> Property:
        """Compare the current displayed value before updating or creating a field."""
        if self.get_property(name) != expected:
            raise ValueError(f"Stale property {name}")
        return self.upsert_property(name, value)

    def iter_properties(self) -> Iterator[Property]:
        """Iterate over footprint properties."""
        return iter(self.properties)

    def outline_items(self, layer_name: str = "Edge.Cuts") -> list[object]:
        """Return footprint-local items that can act as board-outline carriers."""
        items: list[object] = []
        for collection_name in (
            "fp_lines",
            "fp_arcs",
            "fp_rects",
            "fp_circles",
            "fp_polys",
        ):
            for item in getattr(self, collection_name, []) or []:
                if str(getattr(item, "layer", "") or "").strip() == layer_name:
                    items.append(item)
        return items

    def set_variant_override(
        self,
        name: str,
        *,
        dnp: Optional[bool] = None,
        exclude_from_bom: Optional[bool] = None,
        exclude_from_pos_files: Optional[bool] = None,
        exclude_from_sim: Optional[bool] = None,
        fields: "Optional[dict[str, str]]" = None,
        replace_fields: bool = False,
    ) -> FootprintVariant:
        """Merge a standalone variant, preserving unspecified flags and fields."""
        self._require_standalone()
        existing = next((v for v in self.variants if v.name == name), None)
        if existing is None:
            existing = FootprintVariant(name=name)
            self.variants.append(existing)
        if dnp is not None:
            existing.dnp = dnp
        if exclude_from_bom is not None:
            existing.exclude_from_bom = exclude_from_bom
        if exclude_from_pos_files is not None:
            existing.exclude_from_pos_files = exclude_from_pos_files
        if exclude_from_sim is not None:
            existing.exclude_from_sim = exclude_from_sim
        if fields is not None or replace_fields:
            incoming = dict(fields) if fields else {}
            if replace_fields:
                existing.fields = [
                    FootprintVariantField(name=k, value=v) for k, v in incoming.items()
                ]
            else:
                seen: set = set()
                merged: list[FootprintVariantField] = []
                for fv in existing.fields:
                    if fv.name in incoming:
                        merged.append(
                            FootprintVariantField(name=fv.name, value=incoming[fv.name])
                        )
                        seen.add(fv.name)
                    else:
                        merged.append(fv)
                for fname, fvalue in incoming.items():
                    if fname not in seen:
                        merged.append(FootprintVariantField(name=fname, value=fvalue))
                existing.fields = merged
        return existing

    def remove_variant_override(self, name: str) -> bool:
        """Drop the variant override named ``name``. Returns ``True`` if
        a block was removed."""
        self._require_standalone()
        before = len(self.variants)
        self.variants = [v for v in self.variants if v.name != name]
        return len(self.variants) != before

    def to_svg(self, ctx: "SvgRenderContext | None" = None) -> List[str]:
        """Render pads and local graphics. Text, properties and drills are omitted."""
        from .graphic_svg import footprint_svg

        return footprint_svg(self, ctx)

    def get_bounds(self) -> "BoundingBox":
        """Board bounds, using physical pad extents for saved placements."""
        box = BoundingBox()
        t = FootprintTransform(self.at_x, self.at_y, self.at_angle)

        def include(local: BoundingBox):
            if local.is_valid():
                for x in (local.min_x, local.max_x):
                    for y in (local.min_y, local.max_y):
                        box.expand(t.map_point(x, y))

        for pad in self.pads:
            if self._pcb is None:
                include(pad.get_bounds())
            else:
                box.merge(pad.board_bounds)
        for key in (*_GRAPHICS.values(), "fp_text_boxes"):
            if key == "fp_curves" and self._pcb is None:
                continue
            for item in getattr(self, key):
                include(item.get_bounds())
        for prop in self.properties:
            if self._pcb is None or (prop.graphical and not prop.hide):
                include(prop.get_bounds())
        return box


def _properties(
    fp: Footprint, attrs=None, *, placements=None, transform=None
) -> tuple[tuple[Property, ...], list[str]]:
    pcb = fp._pcb
    project = pcb.design.project.source
    if attrs is None:
        attrs = pcb._footprint_attrs[fp.uuid]
    if fp._atom.key[1] == "DOCHEAD":
        # A library Device attribute may name a catalog entry outside the project.
        fields = {
            k: (str(a.body["value"]), a)
            for k, a in attrs.items()
            if a.body.get("value") is not None
        }
        if "Designator" in fields:
            fields["Reference"] = fields["Designator"]
    else:
        fields = _component_fields(project, fp._atom, attrs)
    previous = {p.name: p for p in vars(fp).get("properties", ())}
    props = []
    attr = []
    if definitions := project.documents.get(fp.library_link):
        pads = definitions[0].of("PAD")
        if any(
            pad.body.get("plated") and (pad.body.get("hole") or {}).get("width")
            for pad in pads
        ):
            attr.append("through_hole")
        elif any(pad.body.get("layerId") in (1, 2) for pad in pads):
            attr.append("smd")
    transform = transform or fp.transform
    for key, (raw, atom) in fields.items():
        b = atom.body
        is_attr = atom.key[1] == "ATTR"
        if is_attr and placements is not None:
            b = placements.get(b["key"], b)
        visible = is_attr and (b.get("keyVisible") or b.get("valueVisible"))
        text = _resolve(raw, fields)
        if key == "DNP" and component_flag(key, text, fp.source):
            attr.append("dnp")
        if key == "Add into BOM" and not component_flag(key, text, fp.source):
            attr.append("exclude_from_bom")
        loc = _location(fp, atom)
        prop = Property(
            key,
            text,
            hide=not visible,
            graphical=bool(visible),
            source=loc,
            uuid=atom.key[2] if is_attr else None,
            raw_value=b.get("value") if is_attr else raw,
        )
        if visible:
            prop.at_x, prop.at_y = transform.unmap_point(b["x"] * MIL, -b["y"] * MIL)
            prop.at_angle = b.get("angle", 0) - transform.rotation_deg
            prop.layer = pcb.layer_name(b["layerId"])
            prop.font_size = b.get("fontSize", 50) * MIL
            prop.font_family = b.get("fontFamily", "default")
            prop.stroke_width = b.get("strokeWidth", 0) * MIL
            prop.bold = bool(b.get("bold"))
            prop.mirror = bool(b.get("mirror"))
            prop.knockout = bool(b.get("reverse"))
            prop.effects = _text_effects(
                prop, b.get("origin") or "CENTER_MIDDLE", bool(b.get("italic"))
            )
        props.append(prop)
    for i, prop in enumerate(props):
        old = previous.get(prop.name)
        if old is not None:
            vars(old).update(vars(prop))
            props[i] = old
        object.__setattr__(props[i], "_owner", fp)
    return tuple(props), attr


def _location(fp: Footprint, atom: Atom) -> SourceLocation:
    if atom.uuid == fp.source.document_uuid:
        return fp._pcb._source(atom)
    return replace(
        fp.source,
        document_uuid=atom.uuid,
        path=fp._pcb.design.project_path.parent / atom.path,
        record_id=atom.key[2],
        line=atom.line,
        instance_path=fp.uuid,
    )


def bind_footprint(pcb: EasyEDAPcb, atom: Atom, attrs: dict[str, str]) -> Footprint:
    """Bind a placed component without loading other instances' pads or graphics."""
    b = atom.body
    native = b.get("attrs", {})
    path = attrs.get("Unique ID") or native.get("Unique ID", "")
    if pcb._absolute_paths and path:
        if "/" in path:
            raise ValueError(
                f"Cannot interpret hierarchical instance {path!r} as a flat path"
            )
        path = "/" + path
    fp = Footprint(
        attrs.get("Footprint", ""),
        pcb.layer_name(b["layerId"]),
        b["x"] * MIL,
        -b["y"] * MIL,
        b.get("angle", 0),
        b.get("locked", False),
        FootprintPlacement(path),
        atom.key[2],
        attrs.get("Description"),
        source=pcb._source(atom),
    )
    fp._pcb = pcb
    fp._atom = atom
    for key in ("pads", "attr", "properties", *_GRAPHICS.values()):
        delattr(fp, key)
    return fp


def _mirror_local(item) -> None:
    if isinstance(item, GrText):
        item.at_y = -item.at_y
        item.at_angle = (180 - item.at_angle) % 360
        item.mirror = not item.mirror
    elif isinstance(item, (GrPoly, GrCurve)):
        item.points = [(x, -y) for x, y in item.points]
        if isinstance(item, GrPoly):
            item.sweeps = tuple(-a for a in item.sweeps)
    elif isinstance(item, GrCircle):
        item.center_y = -item.center_y
        item.end_y = -item.end_y
    else:
        item.start_y = -item.start_y
        item.end_y = -item.end_y
        if isinstance(item, GrArc):
            item.mid_y = -item.mid_y


def _graphics(fp: Footprint) -> dict[str, list]:
    pcb = fp._pcb
    result = {k: [] for k in _GRAPHICS.values()}
    if not fp.library_link:
        return result
    definitions = pcb.design.project.source.documents.get(fp.library_link, ())
    if not definitions or definitions[0].kind != "FOOTPRINT":
        raise ValueError(f"Missing footprint definition at {fp.source}")
    bottom = fp.layer == "B.Cu"
    for atom in definitions[0].atoms:
        if atom.key[1] not in {"POLY", "FILL", "STRING", "LINE", "ARC"}:
            continue
        n = atom.body["layerId"]
        if bottom and 1 <= n <= 10:
            n = ((n - 1) ^ 1) + 1
        layer = (
            pcb.layer_name(n) if n <= 14 or n in pcb.copper_layers else f"EasyEDA.{n}"
        )
        for item in graphics(atom, layer, _location(fp, atom)):
            if bottom:
                _mirror_local(item)
            collection = _GRAPHICS[type(item).__name__]
            if isinstance(item, GrLine):
                item = FpLine(**vars(item))
            elif isinstance(item, GrPoly):
                item = FpPoly(**vars(item))
            elif isinstance(item, GrCurve):
                item = FpCurve(**vars(item))
            elif isinstance(item, GrArc):
                item = FpArc(**vars(item))
            elif isinstance(item, GrCircle):
                item = FpCircle(**vars(item))
            elif isinstance(item, GrRect):
                item = FpRect(**vars(item))
            elif isinstance(item, GrText):
                item = FpText("user", **vars(item))
            result[collection].append(item)
    return result
