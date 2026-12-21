# Adapted from kicad_sch_enums.py, kicad_sch_symbol.py, kicad_sch_title_block.py
# kicad_primitives.py, kicad_sym_pin.py, kicad_line_ending.py and kicad_sch_text_box.py in KiCad Monkey c85d679c8de4bbba2abe9d966185f7d45cc93556.
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""Shared pin semantics and schematic value objects. Dimensions are millimetres."""

# Preserve the upstream spelling of public signatures for inspect.signature.
# ruff: noqa: UP037
from __future__ import annotations

from dataclasses import FrozenInstanceError, dataclass, field
from enum import Enum, IntEnum, StrEnum

from .easyeda_design import SourceLocation
from .pcb_graphics import BoundingBox, Stroke, StrokeType


class PinElectricalType(Enum):
    INPUT = "input"
    OUTPUT = "output"
    BIDIRECTIONAL = "bidirectional"
    TRI_STATE = "tri_state"
    PASSIVE = "passive"
    FREE = "free"
    UNSPECIFIED = "unspecified"
    POWER_IN = "power_in"
    POWER_OUT = "power_out"
    OPEN_COLLECTOR = "open_collector"
    OPEN_EMITTER = "open_emitter"
    NO_CONNECT = "no_connect"

    @classmethod
    def _missing_(cls, value):
        return cls.NO_CONNECT if value == "unconnected" else None

    @classmethod
    def from_native(cls, token: str | None) -> PinElectricalType | None:
        """A bare Pro Power type has no declared direction."""
        return {
            "IN": cls.INPUT,
            "OUT": cls.OUTPUT,
            "BI": cls.BIDIRECTIONAL,
            "Passive": cls.PASSIVE,
            "Undefined": cls.UNSPECIFIED,
        }.get(token)


class PinGraphicStyle(Enum):
    LINE = "line"
    INVERTED = "inverted"
    CLOCK = "clock"
    INVERTED_CLOCK = "inverted_clock"
    INPUT_LOW = "input_low"
    CLOCK_LOW = "clock_low"
    OUTPUT_LOW = "output_low"
    EDGE_CLOCK_HIGH = "edge_clock_high"
    NON_LOGIC = "non_logic"

    @classmethod
    def from_native(cls, token: str | None) -> PinGraphicStyle | None:
        return cls.LINE if token == "NONE" else cls.__members__.get(token)


class LabelShape(Enum):
    INPUT = "input"
    OUTPUT = "output"
    BIDIRECTIONAL = "bidirectional"
    TRI_STATE = "tri_state"
    PASSIVE = "passive"
    DOT = "dot"
    ROUND = "round"
    DIAMOND = "diamond"
    RECTANGLE = "rectangle"


class StandardPropertyKey(StrEnum):
    """Standard KiCad schematic/symbol property keys."""

    REFERENCE = "Reference"
    VALUE = "Value"
    FOOTPRINT = "Footprint"
    DATASHEET = "Datasheet"
    DESCRIPTION = "Description"


class StandardSheetPropertyKey(StrEnum):
    """Standard hierarchical sheet property keys."""

    SHEET_NAME = "Sheetname"
    SHEET_FILE = "Sheetfile"
    LEGACY_SHEET_NAME = "Sheet name"
    LEGACY_SHEET_FILE = "Sheet file"


class PropertyId(IntEnum):
    """Standard KiCad property ID numbers (ordinals).

    KiCad assigns fixed ordinal numbers to standard properties.
    User-defined properties start at 5 and increment.
    """

    REFERENCE = 0
    VALUE = 1
    FOOTPRINT = 2
    DATASHEET = 3
    DESCRIPTION = 4
    USER_START = 5


_STANDARD_PROPERTY_ID_BY_KEY: dict[str, PropertyId] = {
    StandardPropertyKey.REFERENCE: PropertyId.REFERENCE,
    StandardPropertyKey.VALUE: PropertyId.VALUE,
    StandardPropertyKey.FOOTPRINT: PropertyId.FOOTPRINT,
    StandardPropertyKey.DATASHEET: PropertyId.DATASHEET,
    StandardPropertyKey.DESCRIPTION: PropertyId.DESCRIPTION,
}


def standard_property_id_for_key(key: str) -> PropertyId | None:
    """Return the fixed KiCad property ordinal for a standard key."""
    return _STANDARD_PROPERTY_ID_BY_KEY.get(str(key))


def property_ordinal(properties, key, requested):
    if requested is not None:
        return int(requested)
    standard = standard_property_id_for_key(key)
    if standard is not None:
        return int(standard)
    used = [int(p.id) for p in properties if p.id is not None]
    return max([int(PropertyId.USER_START) - 1, *used]) + 1


class SourceBound:
    """Only detached values can be edited without a Pro transaction."""

    def _bound(self):
        return vars(self).get("source") is not None or bool(vars(self).get("sources"))

    def __setattr__(self, name, value):
        if name in vars(self) and self._bound():
            raise FrozenInstanceError(f"Cannot assign {name} on a saved Pro object")
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        if self._bound():
            raise FrozenInstanceError(f"Cannot delete {name} on a saved Pro object")
        object.__delattr__(self, name)


@dataclass
class PinAlternate:
    name: str
    electrical_type: PinElectricalType
    graphic_style: PinGraphicStyle


class LineEndingStyle(Enum):
    """KiCad ``LINE_ENDING_STYLE`` tokens."""

    NONE = "none"
    ARROW = "arrow"
    ARROW_OPEN = "arrow_open"
    CIRCLE = "circle"
    SQUARE = "square"

    @classmethod
    def from_token(cls, token: str | None) -> "LineEndingStyle":
        norm = str(token or "").strip().lower()
        for member in cls:
            if member.value == norm:
                return member
        return cls.NONE


@dataclass
class LineEnding:
    """KiCad ``(start_shape ...)`` / ``(end_shape ...)`` sibling declaration."""

    style: LineEndingStyle = LineEndingStyle.NONE
    length: float | None = None
    width: float | None = None
    stroke: Stroke | None = None

    @property
    def is_active(self) -> bool:
        return self.style != LineEndingStyle.NONE


@dataclass
class SchSymbolInstanceVariant:
    """A standalone instance override. No implicit mapping to Pro assembly data."""

    name: str = ""
    dnp: bool | None = None
    exclude_from_sim: bool | None = None
    in_bom: bool | None = None
    on_board: bool | None = None
    in_pos_files: bool | None = None
    fields: list[tuple[str, str]] = field(default_factory=list)
    symbol_override: str | None = field(default=None, kw_only=True)
    pin_map_override: object | None = field(default=None, kw_only=True)


@dataclass
class SchTextBox:
    """Standalone text box. Bounds follow the two saved corners."""

    text: str = ""
    at_x: float = 0.0
    at_y: float = 0.0
    at_angle: float = 0.0
    size_x: float = 0.0
    size_y: float = 0.0
    margins: tuple[float, float, float, float] | None = None
    exclude_from_sim: bool = False
    stroke: Stroke = field(default_factory=Stroke)
    fill: object | None = None
    effects: object | None = None
    uuid: str = ""
    locked: bool = False
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)

    def get_bounds(self) -> "BoundingBox":
        return BoundingBox.from_points(
            ((self.at_x, self.at_y), (self.at_x + self.size_x, self.at_y + self.size_y))
        )


@dataclass(frozen=True)
class PaperSize:
    size: str = "A4"
    width: float | None = None
    height: float | None = None
    portrait: bool = False


@dataclass
class TitleBlock:
    title: str = ""
    date: str = ""
    rev: str = ""
    company: str = ""
    comments: dict[int, str] = field(default_factory=dict)


@dataclass(frozen=True)
class LoadDiagnostic:
    code: str
    source_path: str
    message: str
    object_kind: str = "schematic"
    severity: str = "error"


@dataclass
class Font:
    face: str | None = None
    size_x: float = 1.27
    size_y: float = 1.27
    thickness: float | None = None
    bold: bool = False
    italic: bool = False
    line_spacing: float | None = None
    color: tuple[int, int, int, float] | None = None


@dataclass
class Effects:
    font: Font = field(default_factory=Font)
    justify: list[str] | None = None
    hide: bool = False
    href: str | None = None


@dataclass(frozen=True)
class LabelFont:
    size_x: float | None
    size_y: float | None
    face: str | None
    bold: bool
    italic: bool


@dataclass(frozen=True)
class LabelEffects:
    font: LabelFont
    hide: bool
    align: str | None

    @classmethod
    def from_native(cls, row):
        size = row.get("fontSize")
        if size is not None:
            size *= 0.254
        return cls(
            LabelFont(
                size,
                size,
                row.get("fontFamily"),
                bool(row.get("fontWeight")),
                bool(row.get("italic")),
            ),
            not bool(row.get("valueVisible", True) or row.get("keyVisible")),
            row.get("align"),
        )


@dataclass(frozen=True)
class SchText:
    text: str
    at_x: float | None
    at_y: float | None
    at_angle: float
    uuid: str
    source: SourceLocation
    effects: LabelEffects


@dataclass(frozen=True)
class PageRecord:
    """A native page graphic without a lossless shared primitive."""

    uuid: str
    kind: str
    source: SourceLocation
    body: dict


def color(token):
    if not isinstance(token, str) or len(token) != 7 or not token.startswith("#"):
        return None
    return (int(token[1:3], 16), int(token[3:5], 16), int(token[5:7], 16), 1.0)


def stroke(body):
    style = body.get("strokeStyle") or "DEFAULT"
    return Stroke(
        (body.get("strokeWidth") or 0) * 0.254,
        StrokeType.__members__.get(style, StrokeType.DEFAULT),
        color(body.get("strokeColor")),
    )
