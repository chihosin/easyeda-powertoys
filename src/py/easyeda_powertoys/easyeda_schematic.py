# Public read API adapted from kicad_schematic.py, kicad_design.py,
# kicad_sch_symbol.py and kicad_sch_sheet.py in KiCad Monkey
# c85d679c8de4bbba2abe9d966185f7d45cc93556.
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""Saved schematic definitions and placements. Coordinates are mm, Y down."""

# Preserve the upstream spelling of public signatures for inspect.signature.
# ruff: noqa: UP006, UP035, UP037, UP045
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from .easyeda_design import (
    AmbiguousLookupError,
    DesignDocument,
    EasyEDADesign,
    SourceLocation,
)
from .eprj3 import Atom, Document, Project
from .object_collection import EasyEDAObjectCollection
from .pcb_graphics import Stroke
from .pcb_metadata import EmbeddedFile
from .schematic import (
    TITLE_FIELDS,
    Component,
    Page,
    SymbolKind,
    _page,
    attributes,
    value,
)
from .schematic_graph import _bus, _point, _terminal, _wire, _xy
from .schematic_types import (
    LabelEffects,
    LabelShape,
    LineEnding,
    LoadDiagnostic,
    PageRecord,
    PaperSize,
    PinElectricalType,
    PinGraphicStyle,
    PropertyId,
    SchSymbolInstanceVariant,
    SchText,
    SourceBound,
    StandardPropertyKey,
    StandardSheetPropertyKey,
    TitleBlock,
    color,
    property_ordinal,
    stroke,
)


def _fields(project: Project, comp: Component) -> dict[str, tuple[str, Atom]]:
    return _component_fields(project, comp.record, comp.attrs)


def _component_fields(
    project: Project, record: Atom, attrs: dict[str, Atom]
) -> dict[str, tuple[str, Atom]]:
    fields = {}
    device = value(attrs, "Device")
    if device and (rows := project.documents[device][0].of("META")):
        (meta,) = rows
        fields.update(
            {
                key: (v, meta)
                for key, v in meta.body.get("attributes", {}).items()
                if isinstance(v, str)
            }
        )
    for key, v in record.body.get("attrs", {}).items():
        if isinstance(v, str):
            fields[key] = v, record
    for key, row in attrs.items():
        raw = row.body.get("value")
        if raw is not None:
            fields[key] = str(raw), row
    if "Designator" in fields:
        fields["Reference"] = fields["Designator"]
    if "Value" not in fields and "Name" in fields:
        fields["Value"] = fields["Name"]
    if "Footprint" in fields:
        uid, row = fields["Footprint"]
        if uid in project.documents:
            meta = project.documents[uid][0].of("META")
            if meta and "title" in meta[0].body:
                fields["Footprint"] = meta[0].body["title"], row
    return fields


def _resolve(text: str, fields: dict[str, tuple[str, Atom]]) -> str:
    if text.startswith("={"):
        return re.sub(
            r"\{([^{}]+)\}", lambda m: fields.get(m[1], (m[0], None))[0], text[1:]
        )
    return text


def component_fields(project: Project, comp: Component) -> dict[str, str]:
    """Resolve saved device defaults, placement attributes and page overlays."""
    fields = _fields(project, comp)
    return {key: _resolve(text, fields) for key, (text, _) in fields.items()}


def component_flag(key: str, text: str, source: SourceLocation) -> bool:
    if text.lower() not in ("true", "yes", "1", "false", "no", "0"):
        raise ValueError(f"Invalid {key} at {source}")
    return text.lower() in ("true", "yes", "1")


if TYPE_CHECKING:
    from .easyeda_library import LibSymbol


def _mm(x: float, y: float) -> tuple[float, float]:
    return x * 0.254, -y * 0.254


def _position(body):
    if body.get("x") is None or body.get("y") is None:
        return None, None
    return _mm(*_xy(body))


@dataclass
class SchSheetProperty:
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)
    key: str = ""
    value: str = ""
    at_x: float | None = 0.0
    at_y: float | None = 0.0
    at_angle: float = 0.0
    show_name: bool = False
    do_not_autoplace: bool = False
    hide: bool = False
    effects: LabelEffects | None = None
    id: int | None = field(default=None, kw_only=True)
    source: SourceLocation | None = field(default=None, kw_only=True)
    raw_value: str | None = field(default=None, kw_only=True)
    _owner: _Placement | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def __setattr__(self, key, value):
        owner = vars(self).get("_owner")
        if owner is None:
            if key in vars(self) and vars(self).get("source") is not None:
                raise AttributeError("Read-only schematic property")
            object.__setattr__(self, key, value)
        elif owner.get_property_object(self.key) is not self:
            raise ValueError(f"Detached property {self.key}")
        elif key == "value":
            owner.upsert_property(self.key, value)
        elif key == "hide" and type(value) is bool:
            owner.set_property_visible(self.key, not value)
        else:
            raise AttributeError(f"Unsupported bound property field {key}")


@dataclass
class SchSheetPin(SourceBound):
    name: str = ""
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)
    shape: LabelShape | None = LabelShape.INPUT
    at_x: float = 0.0
    at_y: float = 0.0
    at_angle: float = 0.0
    effects: LabelEffects | None = None
    uuid: str = ""
    source: SourceLocation | None = field(default=None, kw_only=True)


@dataclass
class SchSymbolPin(SourceBound):
    """A placed pin reference, with Pro coordinates attached when available."""

    number: str = ""
    uuid: str = ""
    alternate: str | None = None
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)
    source: SourceLocation | None = field(default=None, kw_only=True)
    name: str = field(default="", kw_only=True)
    shape: LabelShape | None = field(default=LabelShape.INPUT, kw_only=True)
    at_x: float = field(default=0.0, kw_only=True)
    at_y: float = field(default=0.0, kw_only=True)
    at_angle: float = field(default=0.0, kw_only=True)
    effects: LabelEffects | None = field(default=None, kw_only=True)
    no_connect: bool = field(default=False, kw_only=True)
    native_type: str | None = field(default=None, kw_only=True)
    native_shape: str | None = field(default=None, kw_only=True)

    @property
    def electrical_type(self):
        return PinElectricalType.from_native(self.native_type)

    @property
    def graphic_style(self):
        return PinGraphicStyle.from_native(self.native_shape)


@dataclass
class SchSymbolInstance(SourceBound):
    project: str = ""
    path: str = ""
    reference: str = ""
    source: SourceLocation | None = field(default=None, kw_only=True)
    unit: int = 1
    variants: list[SchSymbolInstanceVariant] | tuple[SchSymbolInstanceVariant, ...] = (
        field(default_factory=list)
    )


class _PlacementFlag:
    """Use ordinary constructor flags for detached objects, live fields for Pro."""

    def __init__(self, key, default):
        self.key = key
        self.default = default

    def __set_name__(self, owner, name):
        self.name = name

    def __set__(self, obj, value):
        vars(obj)[self.name] = value

    def __get__(self, obj, owner=None):
        if obj is None:
            return self.default
        if obj.source is None:
            return vars(obj)[self.name]
        default = "yes" if self.default else "no"
        return component_flag(
            self.key, obj.get_property_value(self.key, default), obj.source
        )


@dataclass(kw_only=True)
class _Placement(SourceBound):
    source: SourceLocation | None = None
    custom_properties: dict[str, str] = field(default_factory=dict)
    _sheet: EasyEDASchematic | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )

    def __post_init__(self):
        if self._sheet is not None:
            for prop in self.properties:
                object.__setattr__(prop, "_owner", self)

    def _change(self, key, **fields):
        sheet = self._sheet
        if sheet is None or not self.source.instance_path:
            raise ValueError("Select a specific schematic instance")
        placed = sheet.sheets if isinstance(self, SchSheet) else sheet.symbols
        if not any(item is self for item in placed):
            raise ValueError("Detached schematic placement")
        if isinstance(self, SchSheet) and key == "Name":
            raise ValueError("Sheet identity is protected")
        comp = sheet._native.components[self.uuid]
        if key not in comp.attrs and self.get_property_object(key):
            raise ValueError(
                f"Editing inherited or protected property {key} requires an instance attribute"
            )
        sheet._stage(self.uuid, **fields)
        comp = sheet._native.components[self.uuid]
        for placement in placed:
            if placement.uuid == self.uuid:
                placement._rebind(sheet._properties(comp))

    def _rebind(self, fields):
        existing = {p.key: p for p in self.properties}
        props = []
        for item in fields:
            prop = existing.get(item.key, item)
            for name in (
                "value",
                "raw_value",
                "source",
                "hide",
                "at_x",
                "at_y",
                "at_angle",
                "effects",
                "show_name",
            ):
                object.__setattr__(prop, name, getattr(item, name))
            object.__setattr__(prop, "_owner", self)
            props.append(prop)
        if isinstance(self, SchSheet):
            props.extend(self.properties[-2:])
        object.__setattr__(self, "properties", tuple(props))

    def set_property_visible(self, key: str, visible: bool) -> None:
        if self._sheet is None and self.source is None:
            prop = self.get_property_object(key)
            if prop is None:
                raise KeyError(key)
            prop.hide = not visible
            return
        self._change(key, visible={key: visible})

    def _upsert(self, key, value, property_id=None):
        from .easyeda_library import SymProperty

        key = str(key)
        if self._sheet is not None or self.source is not None:
            if property_id is not None:
                raise NotImplementedError(
                    "Pro attributes do not use KiCad numeric property IDs"
                )
            self._change(key, values={key: value})
            return self.get_property_object(key)
        prop = self.get_property_object(key)
        if prop is not None:
            prop.value = value
            return prop
        if isinstance(self, SchSymbol):
            prop = SymProperty(
                key, value, property_ordinal(self.properties, key, property_id)
            )
        else:
            prop = SchSheetProperty(key, value)
        self.properties.append(prop)
        return prop

    def _remove(self, key):
        prop = self.get_property_object(key)
        if prop is None:
            return False
        if self._sheet is None and self.source is None:
            self.properties.remove(prop)
        else:
            self._change(str(key), delete={str(key)})
        return True


@dataclass
class SchSymbol(_Placement):
    """One placed unit. The native record ID is scoped to its page."""

    lib_id: str = ""
    lib_name: str = ""
    at_x: float = 0.0
    at_y: float = 0.0
    at_angle: float = 0.0
    mirror: Optional[str] = None
    unit: int = 1
    convert: int = 1
    body_style: Optional[int] = field(default=None, kw_only=True)
    exclude_from_sim: bool | None = False
    in_bom: bool = _PlacementFlag("Add into BOM", True)
    on_board: bool = _PlacementFlag("Convert to PCB", True)
    in_pos_files: bool | None = True
    dnp: bool = _PlacementFlag("DNP", False)
    fields_autoplaced: bool | None = False
    properties: list = field(default_factory=list)
    pins: List[SchSymbolPin] = field(default_factory=list)
    instances: List[SchSymbolInstance] = field(default_factory=list)
    uuid: str = ""
    pin_map_override: Any = field(default=None, kw_only=True)

    def __post_init__(self):
        super().__post_init__()
        if self.body_style is not None and self.convert == 1:
            object.__setattr__(self, "convert", self.body_style)

    def get_property_object(self, key: str | StandardPropertyKey):
        return next((p for p in self.properties if p.key == str(key)), None)

    def get_property(self, key: str | StandardPropertyKey) -> Optional[str]:
        prop = self.get_property_object(key)
        return prop.value if prop is not None else None

    def get_property_value(
        self, key: str | StandardPropertyKey, default: str = ""
    ) -> str:
        prop = self.get_property_object(key)
        return prop.value if prop is not None and prop.value is not None else default

    def set_property_value(
        self, key: str | StandardPropertyKey, value: str, *, create: bool = False
    ) -> bool:
        if not create and self.get_property_object(key) is None:
            return False
        self.upsert_property(key, value)
        return True

    def upsert_property(
        self,
        key: str | StandardPropertyKey,
        value: str,
        *,
        property_id: int | PropertyId | None = None,
    ):
        return self._upsert(key, value, property_id)

    def remove_property(self, key: str | StandardPropertyKey) -> bool:
        return self._remove(key)

    def iter_properties(self) -> Iterator[object]:
        return iter(self.properties)

    def _variant_instance(self, instance_path, project):
        if self._sheet is not None or self.source is not None:
            raise NotImplementedError(
                "Pro schematic variants have no verified native writer"
            )
        matches = [
            i
            for i in self.instances
            if (instance_path is None or i.path == instance_path)
            and (project is None or i.project == project)
        ]
        if not matches:
            raise ValueError(
                f"no symbol instance matches project={project!r}, instance_path={instance_path!r} on lib_id={self.lib_id!r}"
            )
        if len(matches) > 1:
            raise ValueError(
                f"multiple symbol instances matched ({len(matches)}); pass instance_path= and/or project= to disambiguate. Candidates: {[(i.project, i.path) for i in matches]}"
            )
        return matches[0]

    def set_variant_override(
        self,
        name: str,
        *,
        dnp: Optional[bool] = None,
        exclude_from_sim: Optional[bool] = None,
        in_bom: Optional[bool] = None,
        on_board: Optional[bool] = None,
        in_pos_files: Optional[bool] = None,
        fields: Optional[Dict[str, str]] = None,
        instance_path: Optional[str] = None,
        project: Optional[str] = None,
        replace_fields: bool = False,
    ) -> SchSymbolInstanceVariant:
        """Update a standalone variant, scoped to one project and instance."""
        variants = self._variant_instance(instance_path, project).variants
        item = next((v for v in variants if v.name == name), None)
        if item is None:
            item = SchSymbolInstanceVariant(name)
            variants.append(item)
        for key, val in (
            ("dnp", dnp),
            ("exclude_from_sim", exclude_from_sim),
            ("in_bom", in_bom),
            ("on_board", on_board),
            ("in_pos_files", in_pos_files),
        ):
            if val is not None:
                setattr(item, key, val)
        if replace_fields or fields is not None:
            incoming = dict(fields or {})
            prior = [] if replace_fields else item.fields
            seen = {k for k, _ in prior}
            item.fields = [(k, incoming.get(k, v)) for k, v in prior] + [
                (k, v) for k, v in incoming.items() if k not in seen
            ]
        return item

    def remove_variant_override(
        self,
        name: str,
        *,
        instance_path: Optional[str] = None,
        project: Optional[str] = None,
    ) -> bool:
        instance = self._variant_instance(instance_path, project)
        before = len(instance.variants)
        instance.variants = [v for v in instance.variants if v.name != name]
        return len(instance.variants) != before

    def draw_symbol(self):
        """Plot this placement's native PART at the symbol origin."""
        from .drawing import draw_symbol

        return draw_symbol(self)

    @property
    def reference(self) -> str:
        return self.get_property_value("Reference")

    @property
    def value(self) -> str:
        return self.get_property_value("Value")

    @property
    def footprint(self) -> str:
        return self.get_property_value("Footprint")


@dataclass
class SchSheetInstance(SourceBound):
    source: SourceLocation | None = field(default=None, kw_only=True)
    project: str = ""
    path: str = ""
    page: str = ""
    variants: list[SchSymbolInstanceVariant] | tuple[SchSymbolInstanceVariant, ...] = (
        field(default_factory=list)
    )


@dataclass(frozen=True)
class SheetInstancePath:
    path: str
    page: str


@dataclass
class SchSheet(_Placement):
    """A placed block may have multiple child pages."""

    at_x: float = 0.0
    at_y: float = 0.0
    size_x: float | None = 50.8
    size_y: float | None = 35.56
    exclude_from_sim: bool | None = False
    in_bom: bool = _PlacementFlag("Add into BOM", True)
    on_board: bool = _PlacementFlag("Convert to PCB", True)
    dnp: bool = _PlacementFlag("DNP", False)
    fields_autoplaced: bool | None = False
    stroke: Stroke | None = field(default_factory=Stroke)
    fill_color: Optional[Tuple[int, int, int, float]] = None
    uuid: str = ""
    properties: List[SchSheetProperty] = field(default_factory=list)
    pins: List[SchSheetPin] = field(default_factory=list)
    instances: List[SchSheetInstance] = field(default_factory=list)
    at_angle: float = field(default=0.0, kw_only=True)
    path_segment: str = field(default="", kw_only=True)

    def get_property_object(
        self,
        key: str | StandardSheetPropertyKey,
        *,
        legacy_key: str | StandardSheetPropertyKey | None = None,
    ) -> SchSheetProperty | None:
        return next(
            (
                p
                for p in self.properties
                if p.key
                in (str(key), str(legacy_key) if legacy_key is not None else None)
            ),
            None,
        )

    def get_property(self, key: str | StandardSheetPropertyKey) -> Optional[str]:
        prop = self.get_property_object(key)
        return prop.value if prop is not None else None

    def get_property_value(
        self,
        key: str | StandardSheetPropertyKey,
        default: str = "",
        *,
        legacy_key: str | StandardSheetPropertyKey | None = None,
    ) -> str:
        prop = self.get_property_object(key, legacy_key=legacy_key)
        return prop.value if prop is not None and prop.value is not None else default

    def set_property_value(
        self, key: str | StandardSheetPropertyKey, value: str, *, create: bool = False
    ) -> bool:
        if not create and self.get_property_object(key) is None:
            return False
        self.upsert_property(key, value)
        return True

    def upsert_property(
        self, key: str | StandardSheetPropertyKey, value: str
    ) -> SchSheetProperty:
        return self._upsert(key, value)

    def remove_property(self, key: str | StandardSheetPropertyKey) -> bool:
        return self._remove(key)

    def iter_properties(self) -> Iterator[SchSheetProperty]:
        return iter(self.properties)

    @property
    def sheet_name(self) -> str:
        return self.get_property_value("Sheetname", legacy_key="Sheet name")

    @property
    def sheet_file(self) -> str:
        return self.get_property_value("Sheetfile", legacy_key="Sheet file")


@dataclass(kw_only=True)
class _Item(SourceBound):
    custom_properties: dict[str, str] = field(default_factory=dict)


@dataclass
class SchJunction(_Item):
    """A derived wire branch, with the LINE sources in place of a native ID."""

    at_x: float = 0.0
    at_y: float = 0.0
    diameter: float = 0.0
    color: Optional[Tuple[int, int, int, float]] = None
    uuid: str = ""
    sources: tuple[SourceLocation, ...] = ()


@dataclass
class SchNoConnect(_Item):
    at_x: float = 0.0
    at_y: float = 0.0
    uuid: str = ""
    source: SourceLocation | None = None


@dataclass
class _Label(_Item):
    text: str = ""
    source: SourceLocation | None = field(default=None, kw_only=True)

    def get_property_value(self, key: str, default: str = "") -> str:
        return next((p.value for p in self.properties if p.key == key), default)


@dataclass
class SchLabel(_Label):
    """A wire name or a free network label."""

    at_x: float = 0.0
    at_y: float = 0.0
    at_angle: float = 0.0
    effects: LabelEffects | None = None
    fields_autoplaced: bool | None = False
    uuid: str = ""
    properties: list = field(default_factory=list)


@dataclass
class _PortLabel(_Label):
    shape: LabelShape | None = LabelShape.INPUT
    at_x: float = 0.0
    at_y: float = 0.0
    at_angle: float = 0.0
    effects: LabelEffects | None = None
    fields_autoplaced: bool | None = False
    uuid: str = ""
    properties: list = field(default_factory=list)


@dataclass
class SchGlobalLabel(_PortLabel):
    """A net flag or a top-level port."""


@dataclass
class SchHierarchicalLabel(_PortLabel):
    """A port on a child sheet."""


@dataclass
class _Line(_Item):
    points: List[Tuple[float, float]] = field(default_factory=list)
    stroke: Stroke = field(default_factory=Stroke)
    uuid: str = ""
    start_shape: Optional[LineEnding] = field(default=None, kw_only=True)
    end_shape: Optional[LineEnding] = field(default=None, kw_only=True)
    source: SourceLocation | None = field(default=None, kw_only=True)
    group_id: str = field(default="", kw_only=True)


class SchWire(_Line):
    """One saved LINE in a connected WIRE group."""

    @property
    def start(self) -> Tuple[float, float]:
        return self.points[0] if self.points else (0.0, 0.0)

    @property
    def end(self) -> Tuple[float, float]:
        return self.points[-1] if self.points else (0.0, 0.0)


@dataclass
class SchBus(_Line):
    """Member names describe the range only, independent of connectivity."""

    members: tuple[str, ...] = field(default=(), kw_only=True)


@dataclass
class SchBusEntry(_Item):
    at_x: float = 0.0
    at_y: float = 0.0
    size_x: float | None = 2.54
    size_y: float | None = 2.54
    stroke: Stroke | None = field(default_factory=Stroke)
    uuid: str = ""
    source: SourceLocation | None = field(default=None, kw_only=True)
    at_angle: float = field(default=0.0, kw_only=True)
    order: int | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class EasyEDASchematicInstance:
    """A page placement. schematic is shared, view applies instance overrides."""

    instance_index: int
    sheet_number: int
    sheet_count: int
    schematic: "EasyEDASchematic"
    source_path: Path | None
    sheet_name: str
    sheet_path: str
    sheet_path_uuids: str
    sheet_instance_path: str | None = None
    sheet_symbol: Optional["SchSheet"] = None
    sheet_symbol_uid: str = ""
    sheet_file: str = ""
    parent_sheet_path: str | None = None
    parent_sheet_path_uuids: str | None = None
    parent_sheet_instance_path: str | None = None
    is_top_level: bool = False

    def draw_page(self, *, references=None, texts=None):
        """Plot the selected occurrence with optional reference and text overrides."""
        from .drawing import draw_page

        return draw_page(self, references=references, texts=texts)

    @property
    def source_key(self) -> str:
        if self.source_path is None:
            return f"schematic-object:{id(self.schematic)}"
        try:
            return str(self.source_path.resolve())
        except (OSError, ValueError):
            return str(self.source_path)

    @property
    def view(self) -> EasyEDASchematic:
        if self.schematic.design is None or self.sheet_instance_path is None:
            return self.schematic
        return self.schematic._view(self.sheet_instance_path)


_OBJECT_LISTS = {
    "LibSymbol": "lib_symbols",
    "SchSymbol": "symbols",
    "SchWire": "wires",
    "SchBus": "buses",
    "SchBusEntry": "bus_entries",
    "SchBusAlias": "bus_aliases",
    "SchNetChain": "net_chains",
    "SchJunction": "junctions",
    "SchNoConnect": "no_connects",
    "SchLabel": "labels",
    "SchGlobalLabel": "global_labels",
    "SchHierarchicalLabel": "hierarchical_labels",
    "SchNetclassFlag": "netclass_flags",
    "SchText": "texts",
    "SchTextBox": "text_boxes",
    "GrPoly": "polylines",
    "GrArc": "arcs",
    "GrCircle": "circles",
    "GrRect": "rectangles",
    "SchBezier": "beziers",
    "SchEllipse": "ellipses",
    "SchEllipseArc": "ellipse_arcs",
    "SchImage": "images",
    "SchTable": "tables",
    "SchGroup": "groups",
    "SchRuleArea": "rule_areas",
    "SchSheet": "sheets",
}


class EasyEDASchematic:
    """A mutable in-memory document. Opening a project returns a bound page."""

    def __new__(cls, path: Path | str | None = None):
        if path is not None:
            return cls.from_file(path)
        return super().__new__(cls)

    def __init__(self, path: Path | str | None = None):
        if path is not None:
            return
        self.design = None
        self.source = None
        self.removed_sheets: set[int] = set()
        self.uuid: str = ""

        self.paper: PaperSize = PaperSize()
        self.title_block: TitleBlock | None = None

        self.lib_symbols: list = []

        self.symbols: list = []
        self.wires: list = []
        self.buses: list = []
        self.bus_entries: list = []
        self.bus_aliases: list = []
        self.net_chains: list = []
        self.junctions: list = []
        self.no_connects: list = []

        self.labels: list = []
        self.global_labels: list = []
        self.hierarchical_labels: list = []
        self.netclass_flags: list = []

        self.texts: list = []
        self.text_boxes: list = []
        self.polylines: list = []
        self.arcs: list = []
        self.circles: list = []
        self.rectangles: list = []
        self.beziers: list = []
        self.ellipses: list = []
        self.ellipse_arcs: list = []
        self.images: list = []
        self.tables: list = []
        self.groups: list = []
        self.rule_areas: list = []

        self.sheets: list = []
        self.sheet_instances: list = []
        self.symbol_instances: list = []

        self.source_path: Optional[Path] = None
        self.sub_schematics: Dict[str, "EasyEDASchematic"] = {}
        self.load_diagnostics: list = []
        self.placeholder: bool = False
        self.placeholder_code: str = ""
        self.placeholder_message: str = ""
        self.embedded_files: list[EmbeddedFile] = []
        self.embedded_fonts: bool = False

    @staticmethod
    def _bind(design: EasyEDADesign, document: Document) -> "EasyEDASchematic":
        page = object.__new__(_BoundSchematic)
        DesignDocument.__init__(page, design, document)
        page._views = {}
        page.load_diagnostics = []
        page.placeholder = False
        page.placeholder_code = ""
        page.placeholder_message = ""
        page.removed_sheets = set()
        return page

    @classmethod
    def load_page(cls, path: Path | str) -> "EasyEDASchematic":
        """Tolerant reader. from_file remains strict for saved projects."""
        try:
            page = cls.from_file(path)
            _ = page._native
            return page
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            page = cls()
            page.source_path = Path(path).resolve()
            page.placeholder = True
            page.placeholder_code = "sheet_file_unreadable"
            page.placeholder_message = str(exc)
            page.load_diagnostics.append(
                LoadDiagnostic(page.placeholder_code, str(page.source_path), str(exc))
            )
            return page

    def to_svg(self, **kwargs) -> str:
        from .drawing import render_schematic_svg

        return render_schematic_svg(self, **kwargs)

    def add_object(self, obj: object) -> object:
        name = _OBJECT_LISTS.get(type(obj).__name__)
        if name is None:
            raise TypeError(f"unsupported schematic object type: {type(obj).__name__}")
        if self.design is not None:
            self._unsupported_topology()
        if getattr(obj, "source", None) is not None or getattr(obj, "sources", ()):
            raise TypeError("Cannot attach a bound schematic object")
        getattr(self, name).append(obj)
        return obj

    def remove_object(self, obj: object) -> bool:
        for name in _OBJECT_LISTS.values():
            items = getattr(self, name)
            for i, item in enumerate(items):
                if item is obj:
                    if self.design is not None:
                        self._unsupported_topology()
                    del items[i]
                    return True
        return False

    @classmethod
    def from_file(
        cls, path: Path | str, *, board: str | None = None, pcb: str | None = None
    ) -> "EasyEDASchematic":
        """Read one .esch2 member, or the first root of a folder project."""
        design = EasyEDADesign.from_file(path, board=board, pcb=pcb)
        member = design.project.member_path
        if member and member.suffix == ".esch2":
            matches = [s for s in design.schematics if s.source_path == member]
            if len(matches) != 1:
                raise AmbiguousLookupError(
                    f"Expected one sheet in {member}", [s.source for s in matches]
                )
            return matches[0]
        if design.top_schematic is None:
            raise ValueError(f"No schematic in {path}")
        return design.top_schematic

    def get_symbol_by_reference(self, ref: str) -> Optional["SchSymbol"]:
        """Get placed symbol by reference designator."""
        for sym in self.symbols:
            if sym.reference == ref:
                return sym
        return None

    def get_lib_symbol(self, lib_id: str) -> Optional["LibSymbol"]:
        """Get library symbol definition by lib_id."""
        for sym in self.lib_symbols:
            if sym.name == lib_id or sym.name.endswith(f":{lib_id}"):
                return sym
            # Also check without library prefix
            if ":" in lib_id:
                _, name = lib_id.rsplit(":", 1)
                if sym.name == name or sym.name.endswith(f":{name}"):
                    return sym
        return None

    def get_lib_symbol_for_symbol(self, symbol: "SchSymbol") -> Optional["LibSymbol"]:
        """Get the library symbol definition for a placed symbol instance."""
        lib_name = getattr(symbol, "lib_name", "") or ""
        if lib_name:
            lib_sym = self.get_lib_symbol(lib_name)
            if lib_sym is not None:
                return lib_sym
        lib_id = getattr(symbol, "lib_id", "") or ""
        return self.get_lib_symbol(lib_id) if lib_id else None

    def get_symbols_by_lib_id(self, lib_id: str) -> List["SchSymbol"]:
        """Get all placed symbols using a given lib_id."""
        return [s for s in self.symbols if s.lib_id == lib_id]

    def get_sheet_by_name(self, name: str) -> Optional["SchSheet"]:
        """Get hierarchical sheet by name."""
        for sheet in self.sheets:
            if sheet.sheet_name == name:
                return sheet
        return None

    def __iter__(self) -> Iterator["SchSymbol"]:
        """Iterate over placed symbols."""
        return iter(self.symbols)

    def __len__(self) -> int:
        """Number of placed symbols."""
        return len(self.symbols)

    # ------------------------------------------------------------------
    # Hierarchical traversal
    # ------------------------------------------------------------------

    def walk_symbols(
        self,
        _sheet_path: str = "",
        *,
        include_off_board_sheets: bool = True,
    ) -> Iterator[tuple["SchSymbol", str, "EasyEDASchematic"]]:
        """Yield every placed symbol across the full sheet hierarchy.

        Each yielded triple is ``(symbol, sheet_path, owning_schematic)``:

        - ``symbol`` is the :class:`SchSymbol` instance.
        - ``sheet_path`` is the hierarchical UUID prefix that prefixes
          this symbol's instance path. The top-level schematic uses
          ``"/<top_uuid>"``; each level of nesting appends
          ``"/<sheet_uuid>"`` (the parent sheet placeholder's UUID),
          using the native instance path segment for saved placements.
        - ``owning_schematic`` is the :class:`EasyEDASchematic` the symbol
          was parsed from, useful for resolving lib_symbols overrides
          local to that sheet.

        Order: top-level symbols first (in placement order), then each
        sub-sheet recursively in sheet declaration order.
        """
        prefix = _sheet_path or ("/" + self.uuid if self.uuid else "")
        for sym in self.symbols:
            yield (sym, prefix, self)
        for sheet in self.sheets:
            if not include_off_board_sheets and not getattr(sheet, "on_board", True):
                continue
            child = self.sub_schematics.get(sheet.sheet_file)
            if child is None:
                continue
            segment = sheet.path_segment or sheet.uuid
            child_prefix = prefix + "/" + segment if segment else prefix
            yield from child.walk_symbols(
                _sheet_path=child_prefix,
                include_off_board_sheets=include_off_board_sheets,
            )

    def walk_sheets(self) -> Iterator[tuple["SchSheet", "EasyEDASchematic"]]:
        """Yield ``(sheet, child_schematic)`` for every sheet in the hierarchy.

        Sheets whose ``Sheetfile`` could not be resolved (missing on
        disk, cycle, etc.) are still yielded with ``child_schematic``
        set to the cached loaded schematic if any, otherwise skipped.
        Top-level sheets are yielded before their descendants.
        """
        for sheet in self.sheets:
            child = self.sub_schematics.get(sheet.sheet_file)
            if child is None:
                continue
            yield (sheet, child)
            yield from child.walk_sheets()

    def iter_objects(self) -> Iterator[object]:
        for name in _OBJECT_LISTS.values():
            yield from getattr(self, name)

    def iter_properties(self) -> Iterator[object]:
        for obj in self.iter_objects():
            iterator = getattr(obj, "iter_properties", None)
            if callable(iterator):
                yield from iterator()
            else:
                yield from getattr(obj, "properties", ()) or ()

    @property
    def objects(self):
        return EasyEDAObjectCollection(self.iter_objects, owner=self)

    @property
    def properties(self):
        return EasyEDAObjectCollection(self.iter_properties, owner=self)

    @property
    def _native(self):
        raise ValueError("Select a saved schematic instance")

    def draw_page(self, *, references=None, texts=None):
        """Plot the selected occurrence with optional reference and text overrides."""
        from .drawing import draw_page

        return draw_page(self, references=references, texts=texts)

    def variables(self) -> dict:
        """Resolve native frame fields and text for this page occurrence."""
        if self.design is None or not self._native.path:
            raise ValueError("Select a specific schematic instance")
        return self.design._schematic_model().variables(self._native.path)["instances"][
            0
        ]

    def _frame(self) -> str:
        frames = [
            key
            for key, c in self._native.components.items()
            if c.kind == SymbolKind.FRAME
        ]
        if len(frames) != 1:
            raise ValueError(f"Expected one title block on {self._native.path}")
        return frames[0]

    def set_variables(self, values=None, *, delete=(), titles=None) -> None:
        if set(titles or {}) - TITLE_FIELDS:
            raise ValueError("Unsupported title field")
        fields = {"@" + k.removeprefix("@"): v for k, v in (values or {}).items()}
        if len(fields) != len(values or {}):
            raise ValueError("Duplicate variable names")
        fields.update(titles or {})
        self._stage(
            self._frame(),
            values=fields,
            delete={"@" + k.removeprefix("@") for k in delete},
        )

    def set_variable(self, key: str, value: str) -> None:
        self.set_variables({key: value})

    def remove_variable(self, key: str) -> bool:
        name = "@" + key.removeprefix("@")
        if name not in self._native.components[self._frame()].attrs:
            return False
        self.set_variables(delete=[key])
        return True

    def set_title(self, key: str, value: str) -> None:
        self.set_variables(titles={key: value})

    def _unsupported_topology(self, *args, **kwargs):
        raise NotImplementedError(
            "Editing existing sheet topology requires reversible native evidence"
        )

    add_symbol = remove_symbol = add_wire = remove_wire = _unsupported_topology


class _BoundSchematic(EasyEDASchematic, DesignDocument):
    """Lazy views share a saved project's model and transaction."""

    def __setattr__(self, name, value):
        descriptor = getattr(type(self), name, None)
        if (
            isinstance(descriptor, cached_property)
            or name in {"source", "design"}
            and name in vars(self)
        ):
            raise AttributeError(f"Cannot replace saved schematic field {name}")
        super().__setattr__(name, value)

    @cached_property
    def symbol_instances(self):
        return tuple(
            i
            for sym in self.symbols
            for i in sym.instances
            if not self._native.path or i.path == self._native.path
        )

    @cached_property
    def paper(self):
        size = self._frame_fields().get("Size")
        return PaperSize(size.strip('"')) if size else None

    def _frame_fields(self):
        frames = [
            c for c in self._native.components.values() if c.kind == SymbolKind.FRAME
        ]
        if len(frames) > 1:
            raise AmbiguousLookupError(
                "Multiple title frames", [self._location(c.record) for c in frames]
            )
        return (
            {key: r.body.get("value") for key, r in frames[0].attrs.items()}
            if frames
            else {}
        )

    @property
    def title_block(self):
        fields = self._frame_fields()
        if not fields:
            return None
        return TitleBlock(
            fields.get("Title") or "",
            fields.get("Date") or "",
            fields.get("Rev") or fields.get("Revision") or "",
            fields.get("Comp") or fields.get("CompanyName") or "",
            {i: fields[f"Comment{i}"] for i in range(1, 10) if f"Comment{i}" in fields},
        )

    @title_block.setter
    def title_block(self, value):
        raise AttributeError("Use set_title on a saved schematic")

    @cached_property
    def texts(self):
        return tuple(
            SchText(
                r.body["value"],
                *_position(r.body),
                r.body.get("rotation") or 0,
                r.key[2],
                self._location(r),
                LabelEffects.from_native(r.body),
            )
            for r in self._document.of("TEXT")
        )

    @cached_property
    def _graphics(self):
        from .easyeda_library import _graphics

        rows = [
            a
            for a in self._document.atoms
            if a.key[1] in {"RECT", "CIRCLE", "ARC", "POLY"}
        ]
        return _graphics(Document(rows), None, self._location)

    @cached_property
    def polylines(self):
        return self._graphics.get("polylines", ())

    @cached_property
    def rectangles(self):
        return self._graphics.get("rectangles", ())

    @cached_property
    def circles(self):
        return self._graphics.get("circles", ())

    @cached_property
    def arcs(self):
        return self._graphics.get("arcs", ())

    def _records(self, kind):
        return tuple(
            PageRecord(r.key[2], kind, self._location(r), deepcopy(r.body))
            for r in self._document.of(kind)
        )

    @cached_property
    def images(self):
        return self._records("OBJ")

    @cached_property
    def embedded_files(self):
        refs = {
            r.body["content"][5:]
            for r in self.images
            if str(r.body.get("content")).startswith("blob:")
        }
        return tuple(
            PageRecord(a.key[2], "BLOB", self._location(a), deepcopy(a.body))
            for docs in self.design.project.source.documents.values()
            if docs[0].kind == "BLOB"
            for a in docs[0].of("BLOB")
            if a.key[2] in refs
        )

    @cached_property
    def embedded_fonts(self):
        return any(
            str(a.body.get("content")).startswith("data:font/")
            for a in self.embedded_files
        )

    @cached_property
    def tables(self):
        return self._records("TABLE")

    @cached_property
    def groups(self):
        return self._records("GROUP")

    @cached_property
    def ellipses(self):
        return self._records("ELLIPSE")

    @cached_property
    def ellipse_arcs(self):
        return self._records("ELLIPSE_ARC")

    @cached_property
    def beziers(self):
        return self._records("BEZIER")

    @cached_property
    def rule_areas(self):
        return self._records("REGION")

    @cached_property
    def netclass_flags(self):
        return self._records("NETCLASS_FLAG")

    @cached_property
    def bus_aliases(self):
        return self._records("BUS_ALIAS")

    @cached_property
    def net_chains(self):
        return self._records("NET_CHAIN")

    @cached_property
    def text_boxes(self):
        return self._records("TEXT_BOX")

    def _invalidate(self) -> None:
        """Rebind loaded definitions and placements when the owner refreshes."""
        for view in self._views.values():
            view._invalidate()
        for sheet in self.__dict__.get("_external_sheets", ()):
            sheet._invalidate()
        for key, descriptor in vars(_BoundSchematic).items():
            if isinstance(descriptor, cached_property):
                self.__dict__.pop(key, None)

    def _stage(self, owner, **changes):
        path = self._native.path
        if not path:
            raise ValueError("Select a specific schematic instance")
        design = self.design
        design.assert_current()
        edit = design._schematic_edit or design._schematic_model().edit(
            expected_digest=design.version
        )
        candidate = edit._candidate(path, owner, **changes)
        design._schematic_edit = candidate if candidate.preview()["actions"] else None
        design._netlist = None
        self.__dict__.pop("_pages", None)
        self.__dict__.pop("_native", None)
        self.__dict__.pop("paper", None)

    @cached_property
    def _external_sheets(self) -> tuple[EasyEDASchematic, ...]:
        owned = {s.uuid for s in self.design._sheets}
        external = {}
        for page in self.design._schematic_model().pages.values():
            uid = page.document.uuid
            if uid not in owned and uid not in external:
                external[uid] = EasyEDASchematic._bind(self.design, page.document)
        return tuple(external.values())

    @cached_property
    def _pages(self) -> tuple[Page, ...]:
        return tuple(
            p
            for p in self.design._schematic_model().pages.values()
            if p.document.uuid == self.uuid
        )

    @cached_property
    def _native(self) -> Page:
        if self.source.instance_path:
            return self.design._schematic_model().pages[self.source.instance_path]
        if len(self._pages) == 1:
            return self._pages[0]
        return _page(self.design.project.source, "", self._document, None)

    def _view(self, path: str) -> EasyEDASchematic:
        if self._native.path == path:
            return self
        if path not in self._views:
            view = EasyEDASchematic._bind(self.design, self._document)
            object.__setattr__(view, "source", replace(self.source, instance_path=path))
            self._views[path] = view
        return self._views[path]

    def _location(self, row: Atom) -> SourceLocation:
        return SourceLocation(
            self.design.project_path.parent / row.path,
            row.line,
            self.source.board_uuid,
            row.uuid,
            self.source.digest,
            row.key[2],
            self._native.path or None,
        )

    def _pins(self, comp: Component) -> Iterator[SchSymbolPin]:
        attrs = attributes(comp.symbol)
        for pin in comp.pins:
            pin_id = pin.key[2]
            fields = attrs[pin_id]
            _, x, y = _terminal(self._native, comp, pin)
            angle = pin.body.get("rotation") or 0
            if comp.record.body.get("isMirror"):
                angle = 180 - angle
            nc = self._native.attrs.get(f"{comp.record.key[2]}-{pin_id}", {}).get(
                "NO_CONNECT", fields.get("NO_CONNECT")
            )
            native = value(fields, "Pin Type")
            electrical = PinElectricalType.from_native(native)
            shape = LabelShape.__members__.get(electrical.name) if electrical else None
            px, py = _mm(x, y)
            yield SchSymbolPin(
                name=value(fields, "Pin Name", ""),
                shape=shape,
                at_x=px,
                at_y=py,
                at_angle=(angle + comp.record.body["rotation"]) % 360,
                uuid=pin_id,
                source=self._location(pin),
                number=value(fields, "Pin Number", ""),
                no_connect=bool(nc and nc.body.get("value") == "yes"),
                native_type=native,
                native_shape=pin.body.get("pinShape"),
            )

    def _properties(self, comp: Component) -> tuple[SchSheetProperty, ...]:
        fields = _fields(self.design.project.source, comp)
        return tuple(
            SchSheetProperty(
                key,
                _resolve(text, fields),
                *_position(row.body) if row.key[1] == "ATTR" else (None, None),
                at_angle=row.body.get("rotation") or 0,
                show_name=bool(row.body.get("keyVisible")),
                source=self._location(row),
                raw_value=row.body.get("value") if row.key[1] == "ATTR" else text,
                hide=not bool(row.body.get("valueVisible")),
                effects=LabelEffects.from_native(row.body)
                if row.key[1] == "ATTR"
                else None,
            )
            for key, (text, row) in fields.items()
        )

    @cached_property
    def lib_symbols(self) -> tuple[LibSymbol, ...]:
        definitions = {}
        for comp in self._native.components.values():
            if comp.kind == SymbolKind.PART and comp.symbol.uuid not in definitions:
                (meta,) = comp.symbol.of("META")
                definitions[comp.symbol.uuid] = self.design.library._sheet_symbol(
                    comp.symbol, self._location(meta)
                )
        return tuple(definitions.values())

    @cached_property
    def symbols(self) -> tuple[SchSymbol, ...]:
        result = []
        for key, comp in self._native.components.items():
            if comp.kind != SymbolKind.PART:
                continue
            row = comp.record
            unit = [part.key[2] for part in comp.symbol.of("PART")].index(comp.part) + 1
            definition = self.get_lib_symbol(comp.symbol.uuid)
            uses = []
            for page in self._pages:
                placed = page.components[key]
                ref = placed.ref
                if page.parent and not page.overlay:
                    from .schematic_graph import _component_identity

                    _, ref = _component_identity(
                        self.design._schematic_model(), page, placed
                    )
                uses.append(
                    SchSymbolInstance(
                        self.design.project.name,
                        page.path,
                        ref,
                        unit,
                        variants=(),
                        source=self._location(row),
                    )
                )
            props = self._properties(comp)
            if self._native.parent and not self._native.overlay:
                ref = next(u.reference for u in uses if u.path == self._native.path)
                props = tuple(
                    replace(p, value=ref) if p.key == "Reference" else p for p in props
                )
            result.append(
                SchSymbol(
                    uuid=key,
                    source=self._location(row),
                    at_x=_mm(*_xy(row.body))[0],
                    at_y=_mm(*_xy(row.body))[1],
                    at_angle=row.body["rotation"],
                    properties=props,
                    lib_id=comp.symbol.uuid,
                    lib_name=definition.name,
                    unit=unit,
                    mirror="y" if row.body.get("isMirror") else None,
                    pins=tuple(self._pins(comp)),
                    instances=tuple(uses),
                    in_pos_files=None,
                    fields_autoplaced=None,
                    exclude_from_sim=None,
                    _sheet=self,
                )
            )
        return tuple(result)

    @cached_property
    def no_connects(self) -> tuple[SchNoConnect, ...]:
        result = []
        for symbol in self.symbols:
            overrides = self._native.attrs
            for pin in symbol.pins:
                if pin.no_connect:
                    nc = overrides.get(f"{symbol.uuid}-{pin.uuid}", {}).get(
                        "NO_CONNECT"
                    )
                    source = self._location(nc) if nc else pin.source
                    result.append(
                        SchNoConnect(pin.at_x, pin.at_y, source.record_id, source)
                    )
        return tuple(result)

    @cached_property
    def sheet_instances(self) -> tuple[SheetInstancePath, ...]:
        return tuple(
            SheetInstancePath("/", str(index))
            for index, page in enumerate(_ordered_pages(self.design), 1)
            if page.document.uuid == self.uuid and not page.parent
        )

    @cached_property
    def sheets(self) -> tuple[SchSheet, ...]:
        result = []
        for key, comp in self._native.components.items():
            if comp.kind != SymbolKind.BLOCK:
                continue
            row = comp.record
            source = self._location(row)
            children = {}
            uses = defaultdict(list)
            paths = (
                {self._native.path}
                if self._native.path
                else {p.path for p in self._pages}
            )
            for index, page in enumerate(_ordered_pages(self.design), 1):
                if page.parent and page.parent[0] in paths and page.parent[1] == key:
                    children[page.document.uuid] = page.document
                    uses[page.document.uuid].append(
                        SchSheetInstance(
                            self.design.project.name,
                            page.path,
                            str(index),
                            variants=(),
                            source=source,
                        )
                    )
            for uid, child in children.items():
                info = self.design.project.source.profile["sheets"][uid]
                name = value(comp.attrs, "Name") or comp.ref or info.get("title") or uid
                if len(children) > 1:
                    name = f"{name}/{info.get('title') or uid}"
                file = child.atoms[0].path
                props = (
                    *self._properties(comp),
                    SchSheetProperty("Sheetname", name, None, None, source=source),
                    SchSheetProperty(
                        "Sheetfile",
                        file,
                        None,
                        None,
                        source=self._location(child.atoms[0]),
                    ),
                )
                boxes = [
                    a.body
                    for a in comp.symbol.of("RECT")
                    if a.body.get("partId") in (None, "", comp.part)
                ]
                box = boxes[0] if len(boxes) == 1 else None
                x, y = _mm(*_xy(row.body))
                result.append(
                    SchSheet(
                        uuid=key,
                        source=source,
                        at_x=x,
                        at_y=y,
                        at_angle=row.body["rotation"],
                        properties=props,
                        pins=tuple(self._pins(comp)),
                        instances=tuple(uses[uid]),
                        path_segment=f"{key}/{uid}" if len(children) > 1 else key,
                        size_x=abs(box["dotX2"] - box["dotX1"]) * 0.254
                        if box
                        else None,
                        size_y=abs(box["dotY2"] - box["dotY1"]) * 0.254
                        if box
                        else None,
                        stroke=stroke(box) if box else None,
                        fill_color=color(box.get("fillColor")) if box else None,
                        fields_autoplaced=None,
                        exclude_from_sim=None,
                        _sheet=self,
                    )
                )
        return tuple(result)

    @cached_property
    def sub_schematics(self) -> dict[str, EasyEDASchematic]:
        files = {s.sheet_file for s in self.sheets}
        selected = {}
        for sheet in self.design.schematics:
            file = sheet.source_path.relative_to(
                self.design.project_path.parent
            ).as_posix()
            if file not in files:
                continue
            if file in selected:
                raise AmbiguousLookupError(
                    f"Multiple sheets in {file}", (selected[file].source, sheet.source)
                )
            selected[file] = sheet
        return selected

    def get_symbol_by_reference(self, ref: str) -> SchSymbol | None:
        matches = [s for s in self.symbols if s.reference == ref]
        if len(matches) > 1 and (
            not matches[0].get_property("Unique ID")
            or len({(s.get_property("Unique ID"), s.lib_id) for s in matches}) > 1
            or len({s.unit for s in matches}) != len(matches)
        ):
            raise AmbiguousLookupError(
                f"Ambiguous reference {ref}", [s.source for s in matches]
            )
        return matches[0] if matches else None

    def get_lib_symbol(self, lib_id: str) -> LibSymbol | None:
        for entry in self.lib_symbols:
            if entry.uuid == lib_id:
                return entry
        matches = [
            s
            for s in self.lib_symbols
            if s.name == lib_id
            or s.name.rsplit(":", 1)[-1] == lib_id.rsplit(":", 1)[-1]
        ]
        if len(matches) > 1:
            raise AmbiguousLookupError(
                f"Ambiguous library symbol {lib_id}", [s.source for s in matches]
            )
        return matches[0] if matches else None

    def get_lib_symbol_for_symbol(self, symbol: SchSymbol) -> LibSymbol | None:
        return self.get_lib_symbol(symbol.lib_id) or self.get_lib_symbol(
            symbol.lib_name
        )

    def get_symbols_by_lib_id(self, lib_id: str) -> list[SchSymbol]:
        return [s for s in self.symbols if s.lib_id == lib_id]

    def get_sheet_by_name(self, name: str) -> SchSheet | None:
        matches = [s for s in self.sheets if s.sheet_name == name]
        if len(matches) > 1:
            raise AmbiguousLookupError(
                f"Ambiguous sheet {name}", [s.source for s in matches]
            )
        return matches[0] if matches else None

    @cached_property
    def _wiring(
        self,
    ) -> tuple[
        tuple[SchWire, ...],
        tuple[SchBus, ...],
        tuple[SchBusEntry, ...],
        tuple[SchLabel, ...],
    ]:
        page = self._native
        lines = defaultdict(list)
        names = defaultdict(list)
        wires = []
        buses = []
        entries = []
        labels = []
        for line in self._document.of("LINE"):
            lines[line.body["lineGroup"]].append(line)
        for label in self._document.of("ATTR"):
            if label.body["key"] == "NET":
                names[label.body["parentId"]].append(label)
            elif label.body["key"] == "_NETLABEL_":
                labels.append(
                    SchLabel(
                        label.body["value"],
                        *_mm(*_xy(label.body)),
                        label.body.get("rotation") or 0,
                        effects=LabelEffects.from_native(label.body),
                        fields_autoplaced=None,
                        uuid=label.key[2],
                        source=self._location(label),
                    )
                )
        for group in self._document.of("WIRE") + self._document.of("BUS"):
            key = group.key[2]
            segments = lines.pop(key, [])
            attrs = names.pop(key, [])
            if group.key[1] == "BUS":
                info = _bus(page, group, segments, attrs)
                for entry in info["entries"]:
                    entries.append(
                        SchBusEntry(
                            *_mm(*entry["point"]),
                            size_x=None,
                            size_y=None,
                            stroke=stroke(segments[0].body)
                            if len(segments) == 1
                            else None,
                            at_angle=entry["rotation"],
                            uuid=entry["id"],
                            source=self._location(group),
                            order=entry["order"],
                        )
                    )
            else:
                _wire(page, group, segments)
                for label in attrs:
                    xy = (
                        _xy(label.body)
                        if label.body.get("x") is not None
                        and label.body.get("y") is not None
                        else _xy(segments[0].body, "start")
                    )
                    labels.append(
                        SchLabel(
                            label.body["value"],
                            *_mm(*xy),
                            label.body.get("rotation") or 0,
                            effects=LabelEffects.from_native(label.body),
                            fields_autoplaced=None,
                            uuid=label.key[2],
                            source=self._location(label),
                        )
                    )
            for line in segments:
                start = _point(page.path, _xy(line.body, "start"))
                end = _point(page.path, _xy(line.body, "end"))
                points = (_mm(*start[1:]), _mm(*end[1:]))
                style = stroke(line.body)
                loc = self._location(line)
                if group.key[1] == "WIRE":
                    wires.append(
                        SchWire(points, style, line.key[2], source=loc, group_id=key)
                    )
                else:
                    buses.append(
                        SchBus(
                            points,
                            style,
                            line.key[2],
                            source=loc,
                            group_id=key,
                            members=tuple(info["members"]),
                        )
                    )
        for unused in (lines, names):
            if unused:
                raise ValueError(
                    f"Missing wire or bus at {next(iter(unused.values()))[0].location()}"
                )
        return tuple(wires), tuple(buses), tuple(entries), tuple(labels)

    @cached_property
    def junctions(self) -> tuple[SchJunction, ...]:
        """Report branches only at graph nodes, ignoring geometric crossings."""
        endpoints = defaultdict(list)
        for wire in self.wires:
            for point in wire.points:
                endpoints[point].append(wire.source)
        return tuple(
            SchJunction(*point, sources=tuple(sources))
            for point, sources in endpoints.items()
            if len(sources) >= 3
        )

    @cached_property
    def wires(self) -> tuple[SchWire, ...]:
        return self._wiring[0]

    @cached_property
    def buses(self) -> tuple[SchBus, ...]:
        return self._wiring[1]

    @cached_property
    def bus_entries(self) -> tuple[SchBusEntry, ...]:
        return self._wiring[2]

    @cached_property
    def labels(self) -> tuple[SchLabel, ...]:
        return self._wiring[3]

    @cached_property
    def _ports(self) -> tuple[_Label, ...]:
        result = []
        for key, comp in self._native.components.items():
            if comp.kind not in (SymbolKind.PORT, SymbolKind.FLAG):
                continue
            row = comp.record
            name = value(comp.attrs, "Global Net Name") or value(comp.attrs, "Name")
            if not name:
                raise ValueError(f"Missing flag name at {row.location()}")
            kind = (
                SchHierarchicalLabel
                if comp.kind == SymbolKind.PORT and any(p.parent for p in self._pages)
                else SchGlobalLabel
            )
            for pin in self._pins(comp):
                result.append(
                    kind(
                        name,
                        pin.shape,
                        pin.at_x,
                        pin.at_y,
                        row.body["rotation"],
                        uuid=key,
                        source=self._location(row),
                        properties=self._properties(comp),
                        fields_autoplaced=None,
                        effects=LabelEffects.from_native(comp.attrs["Name"].body)
                        if "Name" in comp.attrs
                        else None,
                    )
                )
        return tuple(result)

    @cached_property
    def global_labels(self) -> tuple[SchGlobalLabel, ...]:
        return tuple(lab for lab in self._ports if type(lab) is SchGlobalLabel)

    @cached_property
    def hierarchical_labels(self) -> tuple[SchHierarchicalLabel, ...]:
        return tuple(
            lab for lab in self._ports if isinstance(lab, SchHierarchicalLabel)
        )


def _definitions(design: EasyEDADesign) -> list[EasyEDASchematic]:
    """Include reusable blocks from other boards when instantiated here."""
    sheets = design._sheets
    if not sheets or len(design.project.source.boards) == 1:
        return sheets
    return [*sheets, *sheets[0]._external_sheets]


def _ordered_pages(design: EasyEDADesign) -> Iterator[Page]:
    model = design._schematic_model()
    root_order = {s.uuid: i for i, s in enumerate(design._sheets)}
    children = defaultdict(list)
    for page in model.pages.values():
        parent = page.parent
        children[parent[0] if parent else None].append(page)

    def visit(path: str | None) -> Iterator[Page]:
        pages = children.get(path, ())
        if path is None:
            pages = sorted(pages, key=lambda p: root_order[p.document.uuid])
        for page in pages:
            yield page
            yield from visit(page.path)

    yield from visit(None)


def instances(design: EasyEDADesign) -> list[EasyEDASchematicInstance]:
    """Traverse parent first. Pro permits multiple peer root pages."""
    if design.top_schematic is None:
        return []
    model = design._schematic_model()
    definitions = {s.uuid: s for s in design.schematics}
    pages = model.pages
    roots = [p for p in pages.values() if not p.parent]
    metadata = model.project.profile["sheets"]
    ordered = {}

    for page in _ordered_pages(design):
        parent = ordered[page.parent[0]] if page.parent else None
        uid = page.document.uuid
        schematic = definitions[uid]
        info = metadata[uid]
        name = info.get("title") or uid
        symbol = None
        if parent is not None:
            symbol = next(
                s
                for s in parent.view.sheets
                if s.uuid == page.parent[1]
                and s.sheet_file == page.document.atoms[0].path
            )
            name = symbol.sheet_name
            path = parent.sheet_path + name + "/"
            ids = parent.sheet_path_uuids + symbol.path_segment + "/"
        else:
            path = "/" if len(roots) == 1 else "/" + name + "/"
            ids = "/" if len(roots) == 1 else "/" + uid + "/"
        index = len(ordered) + 1
        occurrence = EasyEDASchematicInstance(
            index,
            index,
            len(pages),
            schematic,
            schematic.source_path,
            name,
            path,
            ids,
            page.path,
            symbol,
            symbol.uuid if symbol else "",
            symbol.sheet_file if symbol else "",
            parent.sheet_path if parent else None,
            parent.sheet_path_uuids if parent else None,
            parent.sheet_instance_path if parent else None,
            parent is None,
        )
        ordered[page.path] = occurrence
    return list(ordered.values())
