# Read surface adapted from kicad_symbol_lib.py, kicad_lib_symbol.py,
# kicad_lib_subsymbol.py, kicad_sym_property.py, kicad_sym_pin.py
# and kicad_footprint.py in KiCad Monkey
# c85d679c8de4bbba2abe9d966185f7d45cc93556.
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""Saved Pro definitions. Source revisions and placement overrides remain separate."""

# Preserve the upstream spelling of public signatures for inspect.signature.
# ruff: noqa: UP006, UP035, UP037, UP045
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any, List, Optional

from .easyeda_design import AmbiguousLookupError, EasyEDADesign, SourceLocation
from .easyeda_project import EasyEDAProject
from .eprj3 import Document
from .footprint import FRONT_COPPER_LAYER, Property
from .footprint_metadata import DECLARATION_FIELDS as _DECLARATION_FIELDS
from .graphic_svg import SvgRenderContext
from .library import Library, _bindings, _metadata, _scope, relink
from .object_collection import EasyEDAObjectCollection
from .pcb_graphics import BoundingBox, Stroke
from .schematic import Schematic, SymbolKind, attributes, value
from .schematic_types import (
    Effects,
    PinAlternate,
    PinElectricalType,
    PinGraphicStyle,
    PropertyId,
    SourceBound,
    StandardPropertyKey,
    property_ordinal,
)
from .symbol_graphics import (
    SymArc,
    SymBezier,
    SymCircle,
    SymEllipse,
    SymEllipseArc,
    SymFill,
    SymFillType,
    SymPolyline,
    SymRectangle,
    SymText,
    SymTextBox,
)


@dataclass(frozen=True)
class LibraryUser:
    """One effective component binding, including inherited device defaults."""

    source: SourceLocation
    kind: str
    designator: str | None
    binding: str
    device_uuid: str | None


@dataclass
class SymProperty:
    """A saved ATTR or standalone property. Native keys and record IDs are retained."""

    key: str
    value: str
    id: int = 0
    at_x: float = 0.0
    at_y: float = 0.0
    at_angle: float = 0.0
    effects: Optional[Effects] = None
    show_name: bool = False
    do_not_autoplace: bool = False
    hide: bool = False
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)
    source: SourceLocation | None = field(default=None, kw_only=True)
    font_size: float = field(default=1.27, kw_only=True)

    def __setattr__(self, key, value):
        if key in vars(self) and self.source is not None:
            raise TypeError(
                "Editing a saved symbol attribute requires a project transaction"
            )
        object.__setattr__(self, key, value)

    @property
    def is_reference(self) -> bool:
        return self.id == 0

    @property
    def is_value(self) -> bool:
        return self.id == 1

    @property
    def is_footprint(self) -> bool:
        return self.id == 2

    def get_bounds(self) -> "BoundingBox":
        size = (
            self.effects.font.size_y
            if self.effects and self.effects.font
            else self.font_size
        )
        w, h = len(self.value or "X") * size * 0.35, size / 2
        return BoundingBox(self.at_x - w, self.at_y - h, self.at_x + w, self.at_y + h)


@dataclass
class SymPin(SourceBound):
    """Standalone local pins use Y up. Pro sources use document mm with Y down."""

    electrical_type: PinElectricalType
    graphic_style: PinGraphicStyle
    at_x: float
    at_y: float
    at_angle: float = 0.0
    length: float = 2.54
    name: str = ""
    name_effects: Optional[Effects] = None
    number: str = ""
    number_effects: Optional[Effects] = None
    hide: bool = False
    number_display: Optional[str] = None
    stack_icon_on_name: Optional[bool] = None
    alternates: List[PinAlternate] = field(default_factory=list)
    uuid: Optional[str] = None
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)
    part_id: str | None = field(default=None, kw_only=True)
    source: SourceLocation | None = field(default=None, kw_only=True)

    native_type: str | None = field(default=None, kw_only=True)
    native_shape: str | None = field(default=None, kw_only=True)

    _labels: tuple[SymText, ...] = field(
        default=(), kw_only=True, repr=False, compare=False
    )

    def to_svg(self, ctx: "SvgRenderContext | None" = None) -> list[str]:
        """Render the pin and the visible native labels when bound."""
        from .symbol_svg import pin_svg

        return pin_svg(self, ctx)

    @property
    def end_point(self) -> tuple[float, float]:
        angle = math.radians(self.at_angle if self.source is None else -self.at_angle)
        return self.at_x + self.length * math.cos(
            angle
        ), self.at_y + self.length * math.sin(angle)

    def get_bounds(self) -> "BoundingBox":
        return BoundingBox.from_points(((self.at_x, self.at_y), self.end_point))


@dataclass
class LibSubSymbol(SourceBound):
    """One unit. Embedded units follow PART order, with no inferred alternate style."""

    name: str
    unit: int = 1
    style: int = 0
    unit_name: Optional[str] = None
    arcs: List["SymArc"] = field(default_factory=list)
    circles: List["SymCircle"] = field(default_factory=list)
    polylines: List["SymPolyline"] = field(default_factory=list)
    rectangles: List["SymRectangle"] = field(default_factory=list)
    beziers: List["SymBezier"] = field(default_factory=list)
    ellipses: List["SymEllipse"] = field(default_factory=list)
    ellipse_arcs: List["SymEllipseArc"] = field(default_factory=list)
    texts: List["SymText"] = field(default_factory=list)
    text_boxes: List["SymTextBox"] = field(default_factory=list)
    pins: List["SymPin"] = field(default_factory=list)
    source: SourceLocation | None = field(default=None, kw_only=True)

    _art: tuple = field(default=(), init=False, repr=False, compare=False)

    def _native_plot(self):
        from .drawing import _Plot

        project, rows = self._art
        plot = _Plot(project)
        plot.draw(Document(rows))
        if plot.warnings:
            raise ValueError(", ".join(plot.warnings))
        return plot

    @property
    def is_common(self) -> bool:
        return self.unit == 0

    @property
    def is_demorgan(self) -> bool:
        return self.style == 1

    def to_svg(self, ctx: "SvgRenderContext | None" = None) -> list[str]:
        """Render in the upstream fill, stroke, pin and text order."""
        ctx = ctx or SvgRenderContext()
        groups = (
            self.rectangles,
            self.circles,
            self.polylines,
            self.arcs,
            self.beziers,
            self.ellipses,
            self.ellipse_arcs,
            self.pins,
            self.texts,
            self.text_boxes,
        )
        fragments = [
            fragment
            for group in groups
            for item in group
            for fragment in item.to_svg(ctx)
        ]
        if self._art:
            from html import escape

            plot = self._native_plot()
            fragments.append(
                f'<g transform="scale(0.254)" stroke="{escape(ctx.stroke)}" fill="none">'
                + "".join(plot.elements)
                + "</g>"
            )
        return fragments

    def get_bounds(self) -> "BoundingBox":
        box = BoundingBox()
        if self._art:
            points = self._native_plot().points
            if points:
                box.merge(
                    BoundingBox.from_points((x * 0.254, y * 0.254) for x, y in points)
                )
        for group in (
            self.arcs,
            self.circles,
            self.polylines,
            self.rectangles,
            self.beziers,
            self.ellipses,
            self.ellipse_arcs,
            self.pins,
            self.texts,
            self.text_boxes,
        ):
            for item in group:
                box.merge(item.get_bounds())
        return box


def _named(definitions, name):
    matches = [x for x in definitions if x.name == name]
    if len(matches) > 1:
        raise AmbiguousLookupError(
            f"Ambiguous library name {name}", (x.source for x in matches)
        )
    return matches[0] if matches else None


class _Definition:
    @property
    def users(self) -> tuple[LibraryUser, ...]:
        if self._library is None:
            return ()
        return self._library._users.get(self.uuid, ())

    @property
    def copies(self) -> tuple[SourceLocation, ...]:
        if self._library is None:
            return ()
        return tuple(
            self._library._location(doc.atoms[0])
            for doc in self._library.project.documents[self.uuid]
        )

    @property
    def _doc(self) -> Document:
        return self._library.docs[self.uuid]

    @property
    def description(self) -> str:
        return _metadata(self._doc).get("description") or ""


@dataclass
class LibSymbol(SourceBound, _Definition):
    """Read a library symbol without applying instance or device overrides."""

    name: str
    extends: Optional[str] = None
    pin_numbers_hide: bool = False
    pin_names_hide: bool = False
    pin_names_offset: float = 0.508
    in_bom: bool = True
    on_board: bool = True
    exclude_from_sim: bool = False
    in_pos_files: Optional[bool] = field(default=None, kw_only=True)
    power: bool = False
    power_kind: Optional[str] = None
    duplicate_pin_numbers_are_jumpers: bool = False
    jumper_pin_groups: List[List[str]] = field(default_factory=list)
    has_demorgan_body_styles: bool = False
    body_style_names: List[str] = field(default_factory=list)
    properties: List["SymProperty"] = field(default_factory=list)
    subsymbols: List["LibSubSymbol"] = field(default_factory=list)
    embedded_fonts: List[str] = field(default_factory=list)
    associated_footprints: List[Any] = field(default_factory=list, kw_only=True)
    pin_maps: List[Any] = field(default_factory=list, kw_only=True)
    uuid: str | None = field(default=None, kw_only=True)
    source: SourceLocation | None = field(default=None, kw_only=True)
    identity: str | None = field(default=None, kw_only=True)
    revision: str | None = field(default=None, kw_only=True)
    _library: EasyEDALibrary | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )

    def to_svg(
        self, ctx: "SvgRenderContext | None" = None, unit: int = 1, style: int = 0
    ) -> List[str]:
        """Render common and selected unit fragments in local coordinates."""
        ctx = ctx or SvgRenderContext()
        return [
            svg
            for part in self.subsymbols
            if part.unit in (0, unit) and part.style == style
            for svg in part.to_svg(ctx)
        ]

    def _editable_properties(self) -> list[SymProperty]:
        if self._library is not None or self.source is not None:
            raise TypeError("Editing a saved symbol requires a project transaction")
        if not isinstance(self.properties, list):
            object.__setattr__(self, "properties", list(self.properties))
        return self.properties

    def set_property_value(
        self, key: str | StandardPropertyKey, value: str, *, create: bool = False
    ) -> bool:
        self._editable_properties()
        if not create and self.get_property(key) is None:
            return False
        self.upsert_property(key, value)
        return True

    def upsert_property(
        self,
        key: str | StandardPropertyKey,
        value: str,
        *,
        property_id: int | PropertyId | None = None,
    ) -> "SymProperty":
        props = self._editable_properties()
        key = str(key)
        prop = self.get_property(key)
        if prop is not None:
            prop.value = value
            return prop
        prop = SymProperty(key, value, id=property_ordinal(props, key, property_id))
        props.append(prop)
        return prop

    def remove_property(self, key: str | StandardPropertyKey) -> bool:
        props = self._editable_properties()
        for i, prop in enumerate(props):
            if prop.key == str(key):
                del props[i]
                return True
        return False

    def draw_symbol(self, part: str | None = None):
        """Plot one native PART. Multi-part definitions require its exact ID."""
        from .drawing import draw_symbol

        if self._library is None:
            raise ValueError("Drawing requires a saved Pro symbol")
        return draw_symbol(self, part)

    def get_property(self, key: str | StandardPropertyKey) -> "SymProperty | None":
        key = str(key)
        keys = (key, _ALIASES[key]) if self._library and key in _ALIASES else (key,)
        for candidate in keys:
            matches = [prop for prop in self.properties if prop.key == candidate]
            if matches:
                if self._library and any(
                    prop.value != matches[0].value for prop in matches[1:]
                ):
                    raise AmbiguousLookupError(
                        f"Ambiguous symbol property {key}", (p.source for p in matches)
                    )
                return matches[0]
        return None

    def get_property_value(
        self, key: str | StandardPropertyKey, default: str = ""
    ) -> str:
        prop = self.get_property(key)
        return prop.value if prop is not None else default

    def iter_properties(self) -> Iterator["SymProperty"]:
        return iter(self.properties)

    @property
    def reference(self) -> str:
        return self.get_property_value("Reference", "U")

    @property
    def value(self) -> str:
        return self.get_property_value("Value", self.name)

    @property
    def footprint(self) -> str:
        return self.get_property_value("Footprint")

    @property
    def datasheet(self) -> str:
        return self.get_property_value("Datasheet")

    @property
    def description(self) -> str:
        default = super().description if self._library else ""
        return self.get_property_value("Description", default)

    @property
    def unit_count(self) -> int:
        if isinstance(self.subsymbols, _Parts):
            return max(1, len(self.subsymbols))
        return max(1, max((s.unit for s in self.subsymbols), default=0))

    @property
    def has_demorgan(self) -> bool:
        return any(s.style == 1 for s in self.subsymbols)

    def get_subsymbol(self, unit: int = 1, style: int = 0) -> "LibSubSymbol | None":
        return next(
            (s for s in self.subsymbols if s.unit == unit and s.style == style), None
        )

    @property
    def pins(self) -> tuple[SymPin, ...]:
        return tuple(pin for part in self.subsymbols for pin in part.pins)

    def get_all_pins(self) -> List:
        return list(self.pins)

    def get_bounds(self) -> "BoundingBox":
        box = BoundingBox()
        for sub in self.subsymbols:
            box.merge(sub.get_bounds())
        return box


EasyEDASymPin = SymPin
EasyEDALibSubSymbol = LibSubSymbol
EasyEDALibSymbol = LibSymbol

_ALIASES = {"Reference": "Designator", "Value": "Name", "Datasheet": "UserDocLink"}
_STANDARD_IDS = {
    "Reference": 0,
    "Value": 1,
    "Footprint": 2,
    "Datasheet": 3,
    "Description": 4,
}


def _read_properties(doc, location):
    """Only symbol and unit ATTRs, never the PINs' or placed DEVICE's fields."""
    owners = {"", "$$root", None, *(a.key[2] for a in doc.of("PART"))}
    rows = [
        a
        for a in doc.of("ATTR")
        if a.body.get("parentId") in owners
        and a.body.get("key") not in ("NET", "_NETLABEL_")
    ]
    keys = {a.body["key"] for a in rows}
    ids = dict(_STANDARD_IDS)
    for key, alias in _ALIASES.items():
        if key not in keys:
            ids[alias] = ids[key]
    ordinal = 5
    for a in rows:
        b = a.body
        key, raw = b["key"], b.get("value")
        if key not in ids:
            ids[key] = ordinal
            ordinal += 1
        yield SymProperty(
            key,
            str(raw) if raw is not None else "",
            ids[key],
            (b.get("x") or 0) * 0.254,
            (b.get("y") or 0)
            * (-0.254 if b.get("yAxisDirection", "up") == "up" else 0.254),
            b.get("rotation") or 0,
            show_name=bool(b.get("keyVisible")),
            hide=b.get("valueVisible") is False,
            font_size=(b.get("fontSize") or 5) * 0.254,
            source=location(a),
        )


class _Parts(Sequence[LibSubSymbol]):
    """Defer pin/shape validation until read. A bad part must not hide other definitions."""

    def __init__(self, doc, library):
        self.doc = doc
        self.library = library
        self._pin_ids = {a.key[2] for a in doc.of("PIN")}
        self._labels = [
            a for a in doc.of("ATTR") if a.body.get("parentId") in self._pin_ids
        ]

    def labels_hidden(self, key):
        hidden = {
            a.body["parentId"]
            for a in self._labels
            if a.body["key"] == key and a.body.get("valueVisible") is False
        }
        return bool(hidden) and hidden == self._pin_ids

    @cached_property
    def _parts(self):
        fields = defaultdict(dict)
        for a in self._labels:
            key = a.body["key"]
            if key not in ("Pin Name", "Pin Number", "Pin Type"):
                continue
            parent = fields[a.body["parentId"]]
            if key in parent:
                raise ValueError(f"Ambiguous attribute {key} at {a.location()}")
            parent[key] = a
        return tuple(_read_parts(self.doc, self.library, fields))

    def __getitem__(self, index):
        return self._parts[index]

    def __len__(self):
        return len(self.doc.of("PART"))


def _graphics(doc, part, location):
    groups = defaultdict(list)
    for row in doc.atoms:
        b, kind = row.body, row.key[1]
        if b.get("partId") and b["partId"] != part:
            continue
        if kind not in ("RECT", "LINE", "POLY", "ARC", "CIRCLE", "TEXT"):
            continue
        sx, sy = 0.254, -0.254 if b.get("yAxisDirection", "up") == "up" else 0.254
        common = {"source": location(row), "uuid": row.key[2]}
        if kind == "TEXT":
            groups["texts"].append(
                SymText(
                    b["value"],
                    b["x"] * sx,
                    b["y"] * sy,
                    b.get("rotation") or 0,
                    font_size=(b.get("fontSize") or 5) * sx,
                    origin=b.get("align") or "CENTER_MIDDLE",
                    **common,
                )
            )
            continue
        common["stroke"] = Stroke((b.get("strokeWidth") or 0) * sx)
        if kind in ("RECT", "CIRCLE", "POLY"):
            common["fill"] = SymFill(
                SymFillType.OUTLINE
                if b.get("fillStyle") == "SOLID"
                else SymFillType.NONE
            )
        if kind == "RECT":
            if b.get("rotation"):
                raise ValueError(f"Unsupported rotated rectangle at {row.location()}")
            groups["rectangles"].append(
                SymRectangle(
                    b["dotX1"] * sx,
                    b["dotY1"] * sy,
                    b["dotX2"] * sx,
                    b["dotY2"] * sy,
                    **common,
                )
            )
        elif kind == "CIRCLE":
            x, y = b["centerX"] * sx, b["centerY"] * sy
            groups["circles"].append(SymCircle(x, y, b["radius"] * sx, **common))
        elif kind == "ARC":
            groups["arcs"].append(
                SymArc(
                    b["startX"] * sx,
                    b["startY"] * sy,
                    b["referX"] * sx,
                    b["referY"] * sy,
                    b["endX"] * sx,
                    b["endY"] * sy,
                    **common,
                )
            )
        else:
            if kind == "LINE":
                pts = [
                    (b["startX"] * sx, b["startY"] * sy),
                    (b["endX"] * sx, b["endY"] * sy),
                ]
            else:
                pts = [(p["x"] * sx, p["y"] * sy) for p in b["points"]]
                if b.get("closed") and pts and pts[0] != pts[-1]:
                    pts.append(pts[0])
            groups["polylines"].append(SymPolyline(pts, **common))
    return {k: tuple(v) for k, v in groups.items()}


def _pin_labels(attrs, location):
    for key in ("Pin Number", "Pin Name"):
        atom = attrs.get(key)
        if atom is None:
            continue
        b = atom.body
        if b.get("x") is None or b.get("y") is None:
            continue
        text = ": ".join(
            str(t)
            for t, visible in (
                (key, b.get("keyVisible")),
                (b.get("value"), b.get("valueVisible")),
            )
            if visible and t
        )
        if text:
            sy = -0.254 if b.get("yAxisDirection", "up") == "up" else 0.254
            yield SymText(
                text,
                b["x"] * 0.254,
                b["y"] * sy,
                b.get("rotation") or 0,
                font_size=(b.get("fontSize") or 5) * 0.254,
                origin=b.get("align") or "LEFT_BOTTOM",
                uuid=atom.key[2],
                source=location(atom),
            )


def _read_parts(doc, library, fields):
    location = library._location
    groups = defaultdict(list)
    parts = {p.key[2] for p in doc.of("PART")}
    for a in doc.of("PIN"):
        b = a.body
        attrs = fields[a.key[2]]
        part = b.get("partId")
        if not part and len(parts) == 1:
            part = next(iter(parts))
        if part not in parts:
            raise ValueError(f"Missing or invalid pin part at {a.location()}")
        if b.get("yAxisDirection", "up") != "up":
            raise ValueError(f"Unsupported pin geometry at {a.location()}")
        groups[part].append(
            SymPin(
                PinElectricalType.from_native(value(attrs, "Pin Type")),
                PinGraphicStyle.from_native(b.get("pinShape")),
                b["x"] * 0.254,
                -b["y"] * 0.254,
                b.get("rotation") or 0,
                (b.get("length") or 0) * 0.254,
                name=value(attrs, "Pin Name", ""),
                number=value(attrs, "Pin Number", ""),
                hide=b.get("display") is False,
                uuid=a.key[2],
                part_id=part,
                _labels=tuple(_pin_labels(attrs, location)),
                source=location(a),
                native_type=value(attrs, "Pin Type"),
                native_shape=b.get("pinShape"),
            )
        )
    for i, a in enumerate(doc.of("PART"), 1):
        unit = LibSubSymbol(
            a.key[2],
            i,
            unit_name=a.body.get("title") or a.key[2],
            pins=tuple(groups[a.key[2]]),
            source=location(a),
            **_graphics(doc, a.key[2], location),
        )
        art = [
            r
            for r in doc.atoms
            if r.key[1] in {"OBJ", "TABLE", "ELLIPSE"}
            and (not r.body.get("partId") or r.body["partId"] == a.key[2])
        ]
        if art:
            object.__setattr__(unit, "_art", (library.project, art))
        yield unit


class _SymbolArchive(Library):
    """Use the verified native extraction format with one raw object per symbol."""

    def health(self, **options):
        report = super().health(**options)
        for key in ("assets", "same_name"):
            report[key] = [r for r in report[key] if r["kind"] == "SYMBOL"]
        report["models"] = []
        report["model_status"] = {}
        return report


class EasyEDASymbolLib(SourceBound):
    """Standalone symbol collection or read-only saved definitions in source order."""

    def _bound(self):
        return self._library is not None or isinstance(self.symbols, tuple)

    def __init__(
        self,
        path: Path | str | Sequence[LibSymbol] | None = None,
        *,
        version: int | None = None,
        generator: str | None = None,
        generator_version: str | None = None,
        symbols: Sequence[LibSymbol] | None = None,
        _library=None,
    ):
        """Read a project manifest or collect standalone symbols in memory."""
        if path is not None and symbols is not None:
            raise TypeError("Specify a project or symbols, not both")
        if isinstance(path, (str, Path)):
            loaded = self.from_file(path)
            _library, symbols = loaded._library, loaded.symbols
        elif path is not None:
            symbols = path
        self._library = _library
        self.symbols: list["LibSymbol"] = list(symbols or [])
        if _library is not None or any(s._library is not None for s in self.symbols):
            if any(v is not None for v in (version, generator, generator_version)):
                raise ValueError("Cannot replace saved symbol provenance")
            object.__setattr__(self, "symbols", tuple(self.symbols))
        self.version = version
        self.generator = generator
        self.generator_version = generator_version

    def _editable_symbols(self) -> list[LibSymbol]:
        if self._library is not None or not isinstance(self.symbols, list):
            raise TypeError(
                "Editing a saved symbol collection requires a project transaction"
            )
        return self.symbols

    def add_symbol(self, symbol: "LibSymbol") -> None:
        self._editable_symbols().append(symbol)

    def remove_symbol(self, name: str) -> bool:
        symbols = self._editable_symbols()
        for i, symbol in enumerate(symbols):
            if symbol.name == name:
                del symbols[i]
                return True
        return False

    @classmethod
    def from_file(cls, path: Path | str) -> "EasyEDASymbolLib":
        return EasyEDALibrary.from_file(path).symbol_lib

    @classmethod
    def from_files(cls, files: Iterable[Path | str]) -> "EasyEDASymbolLib":
        """Collect saved definitions in input order. Keep duplicate titles and sources."""
        libraries = []
        for path in files:
            if not Path(path).exists():
                import logging

                logging.getLogger(__name__).warning(
                    "Symbol project not found: %s", path
                )
                continue
            libraries.append(cls.from_file(path))
        if len(libraries) == 1:
            return libraries[0]
        return cls(symbols=tuple(s for library in libraries for s in library))

    @classmethod
    def from_directory(
        cls, directory: Path | str, recursive: bool = True
    ) -> "EasyEDASymbolLib":
        """Read saved project manifests in lexical order, without renaming symbols."""
        root = Path(directory)
        if not root.is_dir():
            import logging

            logging.getLogger(__name__).warning("Symbol directory not found: %s", root)
            return cls()
        return cls.from_files(
            sorted(root.glob("**/*.eprj3" if recursive else "*.eprj3"))
        )

    def split_to_directory(
        self, output_dir: Path | str, overwrite: bool = False
    ) -> int:
        """Extract one saved project's raw SYMBOL documents into a verified bundle.

        Each objects/<sha256> file contains one native symbol. library.json maps
        titles and revisions to the files. Identical reruns write nothing.
        """
        if overwrite:
            raise ValueError("Use a fresh directory for a different revision")
        if self._library is None or self.symbols != self._library.symbol_lib.symbols:
            raise ValueError("Splitting requires one complete saved symbol library")
        return _SymbolArchive(self._library.project).extract(output_dir)["created"]

    def _render_symbol(self, symbol):
        """Resolve a detached derived body without mutating either definition."""
        from dataclasses import replace

        base = symbol
        seen = set()
        while base.extends and not base.subsymbols:
            if base.name in seen:
                raise ValueError(f"Cyclic symbol inheritance at {base.name}")
            seen.add(base.name)
            parent = self.get_symbol(base.extends)
            if parent is None:
                raise ValueError(f"Unknown base symbol {base.extends}")
            base = parent
        if base is symbol:
            return symbol
        return replace(
            symbol,
            extends=None,
            subsymbols=list(base.subsymbols),
            pin_numbers_hide=base.pin_numbers_hide,
            pin_names_hide=base.pin_names_hide,
            pin_names_offset=base.pin_names_offset,
            has_demorgan_body_styles=base.has_demorgan_body_styles,
            body_style_names=list(base.body_style_names),
            embedded_fonts=list(base.embedded_fonts),
        )

    def symbol_to_svg(
        self,
        symbol_name: str,
        *,
        unit: int | None = None,
        part_id: int | None = None,
        style: int = 0,
        theme=None,
        options=None,
    ) -> str:
        from .drawing import SymbolRenderOptions, render_symbol_svg

        symbol = self.get_symbol(symbol_name)
        if symbol is None:
            raise ValueError(
                f"Symbol '{symbol_name}' not found in library. Available symbols: {self.symbol_names()}"
            )
        symbol = self._render_symbol(symbol)
        if unit is not None and part_id is not None and int(unit) != int(part_id):
            raise ValueError(f"unit ({unit}) and part_id ({part_id}) disagree")
        selection = unit if unit is not None else part_id
        selected = 1 if selection is None else int(selection)
        if selected < 1:
            raise ValueError("unit/part_id must be >= 1")
        if selected > symbol.unit_count:
            raise ValueError(
                f"unit {selected} exceeds symbol unit_count {symbol.unit_count} for '{symbol.name}'"
            )
        if options is None:
            options = SymbolRenderOptions()
        options.unit = selected
        options.style = style
        return render_symbol_svg(symbol, theme=theme, options=options)

    def to_svg(
        self, output_dir: Path | str | None = None, *, style: int = 0, theme=None
    ) -> dict[str, dict[int, str]]:
        """Render each library unit, optionally in a fresh directory outside its project."""
        import re

        target = Path(output_dir).resolve() if output_dir is not None else None
        if target is not None and any(
            s._library and target.is_relative_to(s._library.project.manifest.parent)
            for s in self.symbols
        ):
            raise ValueError("Choose an output directory outside the source")
        result = {}
        files = {}
        for s in self.symbols:
            units = result[s.name] = {}
            for unit in range(1, self._render_symbol(s).unit_count + 1):
                units[unit] = self.symbol_to_svg(
                    s.name, unit=unit, style=style, theme=theme
                )
                if target is not None:
                    base = re.sub(r"[^\w.-]", "_", s.name)
                    filename = f"{base}_unit{unit}.svg"
                    if filename.casefold() in files:
                        raise ValueError("Ambiguous SVG filename")
                    files[filename.casefold()] = (filename, units[unit])
        if target is not None:
            target.mkdir()
            created = []
            try:
                for filename, svg in files.values():
                    path = target / filename
                    with path.open("x", encoding="utf-8") as stream:
                        created.append(path)
                        stream.write(svg)
            except BaseException:
                for path in created:
                    path.unlink(missing_ok=True)
                if not any(target.iterdir()):
                    target.rmdir()
                raise
        return result

    def get_symbol(self, name: str) -> "LibSymbol | None":
        if isinstance(self.symbols, list):
            return next((s for s in self.symbols if s.name == name), None)
        return _named(self.symbols, name)

    def symbol_names(self) -> List[str]:
        return [s.name for s in self.symbols]

    def __iter__(self) -> Iterator["LibSymbol"]:
        return iter(self.symbols)

    def __len__(self) -> int:
        return len(self.symbols)

    def __getitem__(self, key: str | int) -> "LibSymbol":
        if isinstance(key, int):
            return self.symbols[key]
        symbol = self.get_symbol(key)
        if symbol is None:
            raise KeyError(f"Symbol '{key}' not found")
        return symbol

    def __contains__(self, name: str) -> bool:
        return self.get_symbol(name) is not None


_LIBRARY_ITEMS = (
    "properties",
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
    "pads",
    "zones",
    "constraints",
    "net_tie_pad_groups",
    "jumper_pad_groups",
    "models",
    "extruded_models",
    "embedded_files",
)

_KNOWN_FOOTPRINT_RECORDS = {
    "DOCHEAD",
    "META",
    "LAYER",
    "LAYER_PHYS",
    "ACTIVE_LAYER",
    "PREFERENCE",
    "CANVAS",
    "ELE_PLACEHOLDER",
    "PAD",
    "ATTR",
    "POLY",
    "FILL",
    "STRING",
    "LINE",
    "ARC",
    "REGION",
    "POUR",
    "OBJ",
}


def _preview_labels(footprint):
    """Resolve detached fields before layer filtering, with the last primary owner."""
    import re

    primary = {"Reference": None, "Value": None, "Description": None}
    legacy = {"reference": "Reference", "value": "Value"}
    labels = []
    for prop in footprint.properties:
        if prop.name in primary:
            primary[prop.name] = (prop, prop.value)
        else:
            labels.append((prop, prop.value))
    for item in footprint.fp_texts:
        if key := legacy.get(getattr(item, "text_type", "")):
            if primary[key] and isinstance(primary[key][0], Property):
                raise ValueError(f"Mixed declarations of {key} require source order")
            primary[key] = (item, item.text)
        else:
            labels.append((item, item.text))
    variables = {p.name: p.value for p in footprint.properties}
    for key, pair in primary.items():
        if pair is not None:
            variables[key] = pair[1]
            yield pair
    lookup = {
        spelling: str(value)
        for key, value in variables.items()
        if key and value is not None
        for spelling in (key, key.lower(), key.upper())
    }
    for item, text in labels:
        if not isinstance(item, Property):
            text = {"%R": "${REFERENCE}", "%V": "${VALUE}"}.get(text, text)
            text = re.sub(r"\$\{([^}]+)\}", lambda m: lookup.get(m[1], m[0]), text)
        yield item, text


def _draw_preview_labels(root, footprint, ctx, translation):
    from xml.etree import ElementTree as ET

    for item, text in _preview_labels(footprint):
        effects = getattr(item, "effects", None)
        if (
            not text
            or not ctx.layer_visible(item.layer)
            or not getattr(item, "graphical", True)
            or getattr(item, "hide", False)
            or getattr(effects, "hide", False)
        ):
            continue
        font = getattr(effects, "font", None)
        transform = (
            f"{translation} translate({ctx.fmt(item.at_x)} {ctx.fmt(item.at_y)})"
        )
        if item.at_angle:
            transform += f" rotate({-item.at_angle:g})"
        if item.is_mirrored:
            transform += " scale(-1 1)"
        style = {
            "transform": transform,
            "fill": ctx.fill,
            "font-size": ctx.fmt(font.size_y if font else item.font_size),
            "text-anchor": {"left": "start", "right": "end"}.get(
                getattr(item, "h_align", None), "middle"
            ),
            "dominant-baseline": {"top": "hanging", "bottom": "text-after-edge"}.get(
                getattr(item, "v_align", None), "central"
            ),
        }
        if font and font.face:
            style["font-family"] = font.face
        if getattr(font, "bold", item.bold):
            style["font-weight"] = "bold"
        if getattr(font, "italic", getattr(item, "italic", False)):
            style["font-style"] = "italic"
        ET.SubElement(root, "text", style).text = str(text)


class EasyEDAFootprint(_Definition):
    """A mutable standalone definition or a revision-bound, read-only library view."""

    def __init__(
        self,
        path: Path | str | None = None,
        name: str = "",
        source: SourceLocation | None = None,
        identity: str | None = None,
        revision: str | None = None,
        _library: EasyEDALibrary | None = None,
        *,
        uuid: str | None = None,
    ) -> None:
        # Preserve both the six-argument library binding and standalone path form.
        if uuid is not None and path is not None:
            raise TypeError("Multiple footprint paths")
        self.uuid = None
        self.name: str = ""
        self.source = source
        self.identity = identity
        self.revision = revision
        if _library is not None:
            self.uuid = uuid if uuid is not None else path
            self.name = name
            self._library = _library
            return
        if source is not None or identity is not None or revision is not None:
            raise ValueError("A saved definition requires its owning library")
        if path is not None:
            if name:
                raise TypeError("The footprint name comes from the project")
            vars(self).update(vars(type(self).from_file(path)))
            return

        self._library = None
        self.name = name
        self.uuid = uuid
        self.layer: str = FRONT_COPPER_LAYER
        self.locked: bool = False
        self.placed: bool = False
        self.descr = None
        self.tags = None
        self.height: Optional[float] = None
        self.attr: list = []
        self.properties: list = []
        self.fp_lines: list = []
        self.fp_arcs: list = []
        self.fp_circles: list = []
        self.fp_rects: list = []
        self.fp_polys: list = []
        self.fp_curves: list = []
        self.fp_ellipses: list = []
        self.fp_ellipse_arcs: list = []
        self.fp_texts: list = []
        self.fp_text_boxes: list = []
        self.pads: list = []
        self.zones: list = []
        self.constraints: list = []
        self.net_tie_pad_groups: list = []
        self.duplicate_pad_numbers_are_jumpers: Optional[bool] = None
        self.jumper_pad_groups: list = []
        self.models: list = []
        self.extruded_models: list = []
        self.embedded_fonts: bool = False
        self.embedded_files: list = []
        self.solder_mask_margin = None
        self.solder_paste_margin = None
        self.solder_paste_margin_ratio = None
        self.clearance = None
        self.zone_connect = None
        self.custom_properties: dict[str, str] = {}

    def __setattr__(self, name, value):
        if vars(self).get("_library") is not None:
            raise AttributeError(
                "Editing a saved footprint requires a project transaction"
            )
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        if vars(self).get("_library") is not None:
            raise AttributeError(
                "Editing a saved footprint requires a project transaction"
            )
        object.__delattr__(self, name)

    @cached_property
    def _declarations(self):
        # Absence can only be inferred on the supported document vocabulary.
        # Do not turn an unknown future record into a negative answer.
        from .footprint_metadata import FootprintDeclarations

        for atom in self._doc.atoms:
            if atom.key[1] not in _KNOWN_FOOTPRINT_RECORDS:
                raise ValueError(
                    f"Unclassified footprint record {atom.key[1]} at {atom.location()}"
                )
        return FootprintDeclarations()

    def write_declarations(self, path: Path | str, draft: EasyEDAFootprint) -> None:
        """Export only supplemental declarations, bound to this saved definition."""
        from .footprint_metadata import write_declarations

        if self._library is None or draft._library is not None:
            raise ValueError("Use a saved footprint and a standalone draft")
        write_declarations(self, Path(path), draft)

    def with_declarations(self, path: Path | str) -> EasyEDAFootprint:
        """Reload supplemental review data into a separate view of this revision."""
        from .footprint_metadata import read_declarations

        if self._library is None:
            raise ValueError("A saved footprint is required")
        result = type(self)(
            self.uuid,
            self.name,
            self.source,
            self.identity,
            self.revision,
            self._library,
        )
        vars(result)["_declarations"] = read_declarations(self, Path(path))
        return result

    def __getattr__(self, name):
        """Resolve only requested groups of a saved definition, preserving child identity."""
        if vars(self).get("_library") is None:
            raise AttributeError(name)
        if name == "pads":
            value = self._saved_pads()
        elif name == "zones":
            value = self._saved_zones()
        elif name == "models":
            from .footprint_metadata import device_models

            value = tuple(device_models(self._library, self.uuid))
        elif name == "embedded_files":
            from .pcb_metadata import document_attachments

            value = tuple(
                document_attachments(
                    self._doc.of("OBJ"), self._library.project, self._library._location
                )
            )
        elif name == "embedded_fonts":
            value = any(f.media_type.startswith("font/") for f in self.embedded_files)
        elif name == "custom_properties":
            from types import MappingProxyType

            value = MappingProxyType(
                {
                    k: str(a.body["value"])
                    for k, a in self._attributes.items()
                    if a.body.get("value") is not None
                }
            )
        elif name == "descr":
            value = super().description
        elif name == "tags":
            value = tuple(_metadata(self._doc).get("tags") or ())
        elif name == "placed":
            value = bool(self._saved_local.placement)
        elif name in _DECLARATION_FIELDS:
            value = getattr(self._declarations, name)
        elif name in _LIBRARY_ITEMS or name in ("attr", "layer", "locked"):
            value = getattr(self._saved_local, name)
        else:
            raise AttributeError(name)
        if isinstance(value, list):
            value = tuple(value)
        vars(self)[name] = value
        return value

    @property
    def _local(self):
        if self._library is not None:
            return self._saved_local
        # A fresh view shares the current lists even after wholesale reassignment.
        from .footprint import Footprint

        return Footprint(
            self.name,
            layer=self.layer,
            attr=self.attr,
            **{name: getattr(self, name) for name in _LIBRARY_ITEMS},
        )

    def _editable(self):
        if self._library is not None or self.source is not None:
            raise TypeError("Editing a saved footprint requires a project transaction")
        return self._local

    def add_object(self, obj: object) -> object:
        """Attach an independent local object without borrowing a project handle."""
        from .footprint import _PCB_FOOTPRINT_OBJECT_LIST_BY_CLASS_NAME

        local = self._editable()
        kind = type(obj).__name__
        if (
            kind in ("FpEllipse", "FpEllipseArc", "ExtrudedModel")
            or _PCB_FOOTPRINT_OBJECT_LIST_BY_CLASS_NAME.get(kind) not in _LIBRARY_ITEMS
        ):
            raise TypeError(f"Unsupported library footprint object {kind}")
        if (
            getattr(obj, "source", None) is not None
            or getattr(obj, "_owner", None) is not None
        ):
            raise ValueError("Object already belongs to a project")
        return local.add_object(obj)

    def remove_object(self, obj: object) -> bool:
        return self._editable().remove_object(obj)

    def set_property_value(
        self, name: str, value: str, *, create: bool = False
    ) -> bool:
        return self._editable().set_property_value(name, value, create=create)

    def upsert_property(self, name: str, value: str) -> Property:
        return self._editable().upsert_property(name, value)

    def remove_property(self, name: str) -> bool:
        return self._editable().remove_property(name)

    def _saved_zones(self):
        """Local Pro keepouts, before any instance reflection or rotation."""
        from .fab.paths import native_path
        from .pcb_objects import Keepout, Zone, ZonePolygon

        if self._doc.of("POUR"):
            raise ValueError("Footprint pours are unsupported")
        zones = []
        kinds = ("TRACK", "VIA", "PAD", "COPPER", "COMPONENT")
        for atom in self._doc.of("REGION"):
            body = atom.body
            rules = tuple(body.get("prohibitType") or ())
            if (
                body.get("regionType") != "PROHIBIT"
                or not rules
                or set(rules).difference(kinds)
                or not body.get("path")
            ):
                raise ValueError(f"Unsupported footprint region {atom.location()}")
            layer = self._library._pcb.layer_name(body["layerId"])
            paths = [native_path(raw) for raw in body["path"]]
            zones.append(
                Zone(
                    uuid=atom.key[2],
                    source=self._library._location(atom),
                    layers=[layer],
                    layers_plural=layer == "*.Cu",
                    locked=body.get("locked", False),
                    name=body.get("name"),
                    prohibited=rules,
                    keepout=Keepout(
                        *("not_allowed" if k in rules else "allowed" for k in kinds)
                    ),
                    polygons=[
                        ZonePolygon(
                            [p[:2] for p in path], pts_segments=[list(p) for p in path]
                        )
                        for path in paths
                    ],
                )
            )
        return tuple(zones)

    def to_svg(
        self,
        layers: Optional[List[str]] = None,
        fill: str = "#000000",
        stroke: str = "#000000",
        black_and_white: bool = True,
        profile: str | None = None,
        options: object | None = None,
    ) -> str:
        """Plot saved artwork, or the standalone pad and graphics preview.

        Detached previews use browser text and omit drills and zones.
        """
        if self._library is None:
            if profile is not None or options is not None:
                raise ValueError("Unsupported footprint rendering options")
            ctx = SvgRenderContext(
                layers=layers, fill=fill, stroke=stroke, black_and_white=black_and_white
            )
            from xml.etree import ElementTree as ET

            def mm(value):
                return f"{round(value, 6) or 0:.6f}".rstrip("0").rstrip(".")

            # Keep local coordinates on each primitive, with the library view
            # translated to its physical page origin. Quantize the page to nm.
            box = self.get_bounds()
            width, height = (
                ("0", "0") if box.is_empty else (mm(box.width), mm(box.height))
            )
            root = ET.Element(
                "svg",
                xmlns="http://www.w3.org/2000/svg",
                width=f"{width}mm",
                height=f"{height}mm",
                viewBox=f"0 0 {width} {height}",
            )
            if not box.is_empty:
                translation = f"translate({mm(-box.min_x)} {mm(-box.min_y)})"
                _draw_preview_labels(root, self, ctx, translation)
                for fragment in self._local.to_svg(ctx):
                    item = ET.fromstring(fragment)
                    item.set(
                        "transform",
                        (translation + " " + item.get("transform", "")).strip(),
                    )
                    root.append(item)
            return ET.tostring(root, encoding="unicode")

        from .fab import LAYERS, FabView
        from .fab.paths import bounds
        from .fab.svg import write_svg_board

        if profile is not None or options is not None or fill != stroke:
            raise ValueError("Unsupported footprint rendering options")
        view = FabView.from_footprint(self._doc)
        aliases = {self._library._pcb.layer_name(n): key for n, key in LAYERS.items()}
        selected = (
            [k for k, v in view.layers.items() if v]
            if layers is None
            else [aliases.get(k, k) for k in layers]
        )
        if unknown := set(selected) - view.layers.keys():
            raise ValueError(f"Unknown footprint layer {sorted(unknown)}")
        paths = [p for k in selected for item in view.layers[k] for p in item.paths]
        if not paths:
            raise ValueError("No drawable footprint geometry")
        styles = {k: {"color": fill} for k in selected} if black_and_white else None
        return write_svg_board(
            view,
            selected,
            frame_mm=bounds(paths),
            margin_mm=1,
            clip_to_outline=False,
            styles=styles,
        )

    def draw_footprint(self):
        """Plot local copper, annotation and holes, with layer and source details."""
        from .drawing import draw_footprint

        if self._library is None:
            raise ValueError("Drawing requires a saved Pro definition")
        return draw_footprint(self)

    @classmethod
    def from_library_file(cls, path: Path | str) -> list[EasyEDAFootprint]:
        return list(EasyEDALibrary.from_file(path).footprints)

    @classmethod
    def from_file(
        cls, path: Path | str, *, uuid: str | None = None, revision: str | None = None
    ) -> EasyEDAFootprint:
        lib = EasyEDALibrary.from_file(path)
        if uuid is None:
            if len(lib.footprints) != 1:
                raise AmbiguousLookupError(
                    "Select one footprint UUID", (fp.source for fp in lib.footprints)
                )
            uuid = lib.footprints[0].uuid
        fp = lib.footprint(uuid, revision=revision)
        if fp is None:
            raise KeyError(uuid)
        return fp

    def _saved_pads(self):
        from .fab.paths import PlacedPad, Pose
        from .pad import bind_pad

        pcb = self._library._pcb
        pads = []
        for a in self._doc.of("PAD"):
            physical = PlacedPad(
                "",
                a.key[2],
                "",
                a.body,
                Pose(),
                pcb.copper_layers,
                pcb._solder_defaults,
            )
            pad = bind_pad(pcb, None, a, physical)
            pad.source = self._library._location(a)
            pads.append(pad)
        return tuple(pads)

    @cached_property
    def _attributes(self):
        attrs = {}
        for atom in self._doc.of("ATTR"):
            if atom.body.get("parentId"):
                continue
            key = atom.body["key"]
            if key in attrs:
                raise ValueError(f"Duplicate footprint property {key}")
            attrs[key] = atom
        return attrs

    @cached_property
    def _saved_local(self):
        from .footprint import Footprint, _graphics, _properties

        pcb = self._library._pcb
        local = Footprint(self.uuid, pads=list(self.pads), source=pcb.source)
        local._pcb = pcb
        local._atom = self._doc.atoms[0]
        local.properties, local.attr = _properties(local, self._attributes)
        local.__dict__.update(_graphics(local))
        return local

    @property
    def description(self):
        return self.descr

    @property
    def reference(self) -> Optional[str]:
        return self.get_property("Reference")

    @property
    def value(self) -> Optional[str]:
        return self.get_property("Value")

    def get_property_object(self, name: str) -> Property | None:
        return self._local.get_property_object(name)

    def get_property(self, name: str) -> str | None:
        return self._local.get_property(name)

    def get_property_value(self, name: str, default: str = "") -> str:
        return self._local.get_property_value(name, default)

    def iter_properties(self) -> Iterator[Property]:
        return iter(self.properties)

    @property
    def is_dnp(self) -> bool:
        return self._local.is_dnp

    @property
    def is_excluded_from_bom(self) -> bool:
        return self._local.is_excluded_from_bom

    @property
    def is_excluded_from_sim(self) -> bool:
        return self._local.is_excluded_from_sim

    @property
    def is_excluded_from_pos_files(self) -> bool:
        return self._local.is_excluded_from_pos_files

    def iter_objects(self) -> Iterator[object]:
        """Library order puts graphics before pads, unlike a placed footprint."""
        for name in _LIBRARY_ITEMS:
            yield from getattr(self, name)

    @property
    def objects(self) -> EasyEDAObjectCollection[object]:
        return EasyEDAObjectCollection(self.iter_objects, owner=self)

    def get_bounds(self) -> "BoundingBox":
        return self._local.get_bounds()

    def edit_pad(
        self,
        number: str,
        *,
        users,
        expected_digest: str,
        local_id: str | None = None,
        **options,
    ):
        """Plan an authorized manufacturing change across all copies of this revision."""
        if self._library is None:
            raise ValueError("Shared pad edits require a saved Pro definition")
        if expected_digest != self._library.project.digest:
            raise ValueError("Stale project")
        actual = tuple(users)
        if (
            not actual
            or len(actual) != len(self.users)
            or set(actual) != set(self.users)
        ):
            raise ValueError(f"Specify all footprint users for {self.uuid}")
        from .fabrication import _PadProcessEdit

        return _PadProcessEdit.create(self, number, local_id, options)


class EasyEDALibrary(Library):
    """Project-wide embedded library. No online lookups or standalone authoring."""

    @classmethod
    def from_file(cls, path: Path | str) -> EasyEDALibrary:
        return cls(EasyEDAProject.from_file(path).source)

    @cached_property
    def _pcb(self):
        pcb = EasyEDADesign(EasyEDAProject(self.project)).pcb
        if pcb is None:
            raise ValueError("Pad stack requires a saved PCB")
        return pcb

    def _location(self, a, board=None, path=None):
        if board is None and len(self.project.boards) == 1:
            board = next(iter(self.project.boards))
        return SourceLocation(
            self.project.manifest.parent / a.path,
            a.line,
            board or "",
            a.uuid,
            self.project.digest,
            a.key[2],
            path,
        )

    @cached_property
    def _users(self):
        users = defaultdict(list)

        def index(board, doc, record, attrs, path=None):
            fields = dict(record.body.get("attrs", {}))
            fields.update(
                {
                    k: a.body["value"]
                    for k, a in attrs.items()
                    if a.body.get("value") is not None
                }
            )
            device = fields.get("Device")
            if device and (
                device not in self.docs or self.docs[device].kind != "DEVICE"
            ):
                raise ValueError(f"Broken Device {device} at {record.location()}")
            defaults = _bindings(self.docs[device]) if device else {}
            for key in ("Symbol", "Footprint"):
                base = defaults.get(key)
                target = fields.get(key) or base
                if not target:
                    continue
                if target not in self.docs or self.docs[target].kind != key.upper():
                    raise ValueError(f"Broken {key} {target} at {record.location()}")
                binding = (
                    "device"
                    if not fields.get(key)
                    else "override"
                    if base and target != base
                    else "explicit"
                )
                users[target].append(
                    LibraryUser(
                        self._location(record, board, path),
                        doc.kind,
                        fields.get("Designator"),
                        binding,
                        device,
                    )
                )

        for board in self.project.boards.values():
            for pcb in board.pcbs:
                fields = attributes(pcb)
                for record in pcb.of("COMPONENT"):
                    index(board.uuid, pcb, record, fields[record.key[2]])
            if board.sheets:
                for path, page in Schematic(self.project, board.uuid).pages.items():
                    for comp in page.components.values():
                        index(board.uuid, page.document, comp.record, comp.attrs, path)
        return {key: tuple(rows) for key, rows in users.items()}

    @cached_property
    def _symbol_views(self) -> dict[str, LibSymbol]:
        return {}

    def _sheet_symbol(self, doc: Document, source: SourceLocation) -> LibSymbol:
        """Share a definition even when an old sheet lacks a library revision."""
        if doc.uuid not in self._symbol_views:
            _, identity, revision = _scope(doc)
            parts = _Parts(doc, self)
            meta = _metadata(doc)
            physical = meta.get("docType", SymbolKind.PART) == SymbolKind.PART
            self._symbol_views[doc.uuid] = LibSymbol(
                meta.get("title") or doc.uuid,
                pin_numbers_hide=parts.labels_hidden("Pin Number"),
                pin_names_hide=parts.labels_hidden("Pin Name"),
                in_bom=physical,
                on_board=physical,
                uuid=doc.uuid,
                source=self._location(doc.atoms[0]) if revision else source,
                identity=identity,
                revision=revision,
                _library=self,
                properties=tuple(_read_properties(doc, self._location)),
                subsymbols=parts,
            )
        return self._symbol_views[doc.uuid]

    def _definition(self, doc, cls):
        _, identity, revision = _scope(doc)
        if not isinstance(revision, str) or not revision:
            raise ValueError(f"Missing library revision {doc.uuid}")
        if cls is LibSymbol:
            return self._sheet_symbol(doc, self._location(doc.atoms[0]))
        return cls(
            doc.uuid,
            _metadata(doc).get("title") or doc.uuid,
            self._location(doc.atoms[0]),
            identity,
            revision,
            self,
        )

    @cached_property
    def symbol_lib(self) -> EasyEDASymbolLib:
        return EasyEDASymbolLib(
            tuple(
                self._definition(d, EasyEDALibSymbol)
                for d in self.docs.values()
                if d.kind == "SYMBOL"
            ),
            _library=self,
        )

    @cached_property
    def footprints(self) -> tuple[EasyEDAFootprint, ...]:
        return tuple(
            self._definition(d, EasyEDAFootprint)
            for d in self.docs.values()
            if d.kind == "FOOTPRINT"
        )

    def get_footprint(self, name: str) -> EasyEDAFootprint | None:
        return _named(self.footprints, name)

    @staticmethod
    def _exact(items, uuid, revision):
        item = next((x for x in items if x.uuid == uuid), None)
        if item and revision is not None and item.revision != revision:
            raise ValueError(f"Wrong library revision for {uuid}")
        return item

    def footprint(
        self, uuid: str, *, revision: str | None = None
    ) -> EasyEDAFootprint | None:
        return self._exact(self.footprints, uuid, revision)

    def symbol(
        self, uuid: str, *, revision: str | None = None
    ) -> EasyEDALibSymbol | None:
        return self._exact(self.symbol_lib, uuid, revision)

    def relink(self, directory, *, expected_digest: str):
        return relink(self.project, directory, expected_digest=expected_digest)
