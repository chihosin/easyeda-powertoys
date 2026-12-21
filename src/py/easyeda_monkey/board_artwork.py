# Public drawing values adapted from KiCad Monkey kicad_pcb_other.py
# c85d679c8de4bbba2abe9d966185f7d45cc93556, Copyright 2026 Wavenumber LLC (MIT).
"""Detached board annotations for SDK exchange. Never injected into copper."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, fields, is_dataclass
from enum import Enum
from types import UnionType
from typing import (
    Any,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)

from .pcb_graphics import Stroke


@dataclass
class BarcodeMargins:
    x: float = 0.0
    y: float = 0.0


@dataclass
class Barcode:
    at_x: float = 0.0
    at_y: float = 0.0
    at_angle: float = 0.0
    layer: str = "F.SilkS"
    width: float = 0.0
    height: float = 0.0
    text: str = ""
    text_height: float = 1.0
    barcode_type: str = "code39"
    ecc_level: str | None = None
    locked: bool = False
    show_text: bool = True
    knockout: bool = False
    margins: BarcodeMargins = field(default_factory=BarcodeMargins)
    uuid: str | None = None
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)


@dataclass
class GeneratedProperty:
    name: str = ""
    raw_sexp: list = field(default_factory=list)


@dataclass
class GeneratedObject:
    uuid: str | None = None
    generator_type: str = ""
    name: str = ""
    layer: str = ""
    locked: bool = False
    properties: list[GeneratedProperty] = field(default_factory=list)
    members: list[str] = field(default_factory=list)
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)


@dataclass
class TableCell:
    text: str = ""
    start_x: float = 0.0
    start_y: float = 0.0
    end_x: float = 0.0
    end_y: float = 0.0
    margins: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    span: tuple[int, int] = (1, 1)
    angle: float = 0.0
    layer: str = "F.Cu"
    locked: bool = False
    knockout: bool = False
    effects: dict | None = None
    render_cache: dict | None = None
    uuid: str | None = None
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)


@dataclass
class Table:
    column_count: int = 1
    layer: str = "F.Cu"
    border_external: bool = True
    border_header: bool = False
    border_stroke: Stroke | None = None
    separators_rows: bool = True
    separators_cols: bool = True
    separators_stroke: Stroke | None = None
    column_widths: list[float] = field(default_factory=list)
    row_heights: list[float] = field(default_factory=list)
    cells: list[TableCell] = field(default_factory=list)
    uuid: str | None = None
    locked: bool = False
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)


@dataclass
class DrillSymbolAssignment:
    key: str = ""
    mark_mode: str = "shape"
    shape_index: int | None = None
    letter: str | None = None
    descr: str | None = None


@dataclass
class DrillSymbolProfile:
    name: str = ""
    group_by: list[str] = field(
        default_factory=lambda: [
            "size",
            "slot",
            "plating",
            "span",
            "operation",
            "post_machining",
        ]
    )
    default_marks: str = "shapes_then_letters"
    size: float = 1.5
    width: float = 0.15
    freeze_assignments: bool = True
    assignments: list[DrillSymbolAssignment] = field(default_factory=list)


@dataclass
class GeneratedTableColumn:
    id: str = ""
    name: str | None = None
    justify: str | None = None
    width: float | None = None
    hide: bool = False


@dataclass
class DrillChartFilter:
    plated: bool = True
    npth: bool = True
    vias: bool = True
    slots: bool = True
    backdrill: bool = True
    castellated: bool = True


@dataclass
class StackupTable(Table):
    units: str | None = None
    precision: int | None = None
    columns: list[GeneratedTableColumn] = field(default_factory=list)
    row_keys: list[tuple[int, str]] = field(default_factory=list)


@dataclass
class DrillChart(StackupTable):
    filter: DrillChartFilter | None = None
    totals: bool | None = None
    symbol_column: int | None = None
    row_shapes: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class DrillMap:
    uuid: str | None = None
    locked: bool = False
    layer: str = "F.Fab"
    offset_x: float = 0.0
    offset_y: float = 0.0
    size: float = 1.5
    span_all: bool = True
    span_start: str | None = None
    span_end: str | None = None
    span_backdrill: bool = False
    span_npth: bool = False
    outline_slots: bool = True
    guide_cross: bool = False
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)


@dataclass
class ConstraintMember:
    item_uuid: str
    anchor: str = "whole"
    index: int | None = None


@dataclass
class Constraint:
    constraint_type: str = "undefined"
    uuid: str | None = None
    members: list[ConstraintMember] = field(default_factory=list)
    value: float | None = None
    driving: bool = True
    custom_properties: dict[str, str] = field(default_factory=dict)


ARTWORK = {
    Barcode: "barcodes",
    Constraint: "constraints",
    Table: "tables",
    DrillMap: "drill_maps",
    DrillChart: "drill_charts",
    StackupTable: "stackup_tables",
    GeneratedObject: "generated_items",
}


def encode(value):
    """Encode explicitly supplied values without executable type tags."""
    if isinstance(value, Enum):
        return encode(value.value)
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: encode(getattr(value, f.name)) for f in fields(value) if f.init}
    if isinstance(value, (list, tuple)):
        return [encode(v) for v in value]
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        return {k: encode(v) for k, v in value.items()}
    if (
        value is None
        or type(value) in (int, bool, str)
        or (type(value) is float and math.isfinite(value))
    ):
        return value
    raise ValueError(f"Unsupported annotation data {type(value).__name__}")


def restore(value, expected):
    """Only the caller selects constructors. Unknown fields and bad numbers fail."""
    origin = get_origin(expected)
    args = get_args(expected)
    if expected is Any:
        return encode(value)
    if origin in (UnionType, Union):
        for choice in args:
            try:
                return restore(value, choice)
            except (TypeError, ValueError):
                pass
    elif isinstance(expected, type) and issubclass(expected, Enum):
        return expected(value)
    elif is_dataclass(expected) and isinstance(value, dict):
        hints = get_type_hints(expected)
        if set(value) - {f.name for f in fields(expected) if f.init}:
            raise ValueError(f"Unexpected {expected.__name__} field")
        return expected(**{k: restore(v, hints[k]) for k, v in value.items()})
    elif (origin or expected) is list and isinstance(value, list):
        return [restore(v, args[0] if args else Any) for v in value]
    elif (origin or expected) is tuple and isinstance(value, list):
        if not args or args[-1] is Ellipsis:
            return tuple(restore(v, args[0] if args else Any) for v in value)
        return tuple(restore(v, t) for v, t in zip(value, args, strict=True))
    elif (origin or expected) is dict and isinstance(value, dict):
        kt, vt = args or (str, Any)
        return {restore(k, kt): restore(v, vt) for k, v in value.items()}
    elif (
        expected is float
        and type(value) in (int, float)
        and math.isfinite(value)
        or expected is type(value)
        and expected in (int, str, bool, type(None))
    ):
        return value
    raise ValueError(f"Expected {expected}, got {type(value).__name__}")
