# Adapted from KiCad Monkey kicad_pcb_other, kicad_model, kicad_fp_ellipse
# and kicad_ellipse_math at c85d679c8de4bbba2abe9d966185f7d45cc93556.
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""Standalone footprint metadata and saved Pro device-to-model associations."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, fields
from pathlib import Path
from tempfile import TemporaryDirectory

from .board_artwork import Constraint, encode, restore
from .easyeda_design import SourceLocation
from .eprj3 import compact, decode, inventory
from .library import _bindings, _model
from .pcb_graphics import BoundingBox, FillType, Stroke
from .transaction import _publish

XYZ = tuple[float, float, float]


@dataclass
class PadNameGroup:
    pad_names: tuple[str, ...] = ()
    raw_token: str | None = None

    def __bool__(self) -> bool:
        return bool(self.pad_names)


@dataclass
class Model:
    path: str
    offset: XYZ = (0.0, 0.0, 0.0)
    scale: XYZ = (1.0, 1.0, 1.0)
    rotate: XYZ = (0.0, 0.0, 0.0)
    _raw_sexp: list | None = field(default=None, repr=False)
    hidden: bool | None = None
    opacity: float | None = None


@dataclass
class ExtrudedModel:
    overall_height: float = 0.0
    body_pcb_gap: float = 0.0
    layer: str = "auto"
    material: str = "plastic"
    color: tuple[float, float, float, float] | None = None
    offset: XYZ = (0.0, 0.0, 0.0)
    scale: XYZ = (1.0, 1.0, 1.0)
    rotate: XYZ = (0.0, 0.0, 0.0)
    hidden: bool | None = None
    uuid: str | None = None


@dataclass(frozen=True)
class DeviceModel:
    """One DEVICE default. Preserve Pro transforms without inferring scale or axes."""

    path: str
    device_uuid: str
    title: str | None
    transform: str | None
    status: str
    source: SourceLocation


def device_models(library, footprint_uuid):
    for doc in library.docs.values():
        if doc.kind != "DEVICE":
            continue
        fields = _bindings(doc)
        if fields.get("Footprint") != footprint_uuid or not fields.get("3D Model"):
            continue
        row = _model(doc.uuid, fields, library.project.files)
        if row.get("invalid_transform") or row["status"] == "invalid":
            raise ValueError(f"Invalid model reference on device {doc.uuid}")
        yield DeviceModel(
            row["model"],
            doc.uuid,
            row["title"],
            row["transform"],
            row["status"],
            library._location(doc.of("META")[0]),
        )


@dataclass
class _Ellipse:
    center_x: float
    center_y: float
    major_radius: float
    minor_radius: float
    rotation_angle: float = 0.0
    custom_properties: dict[str, str] = field(default_factory=dict, kw_only=True)

    def get_bounds(self) -> BoundingBox:
        """Follow the upstream 0.02 mm chord tolerance in the local Y-down frame."""
        a, b = abs(self.major_radius), abs(self.minor_radius)
        rotation = self.rotation_angle
        arc = isinstance(self, FpEllipseArc)
        start = self.start_angle if arc else 0
        sweep = (self.end_angle - start) % 360 if arc else 360
        if sweep <= 1e-9:
            sweep = 360
        if a < b:
            a, b = b, a
            rotation += 90
            if arc:
                start -= 90
        angle = math.radians(rotation)
        c, s = math.cos(angle), math.sin(angle)
        step = max(2 * math.acos(1 - 0.02 / a), 1e-4) if a > 0.02 else None
        segments = math.ceil(math.radians(sweep) / step) if step else 48
        count = max(16, int(48 * sweep / 360), min(segments, 256))
        box = BoundingBox()
        for i in range(count + int(arc)):
            t = math.radians(start + sweep * i / count)
            x, y = a * math.cos(t), b * math.sin(t)
            box.expand((self.center_x + x * c - y * s, self.center_y + x * s + y * c))
        return box.expand_by(max(0, self.stroke.width if self.stroke else 0.12) / 2)


@dataclass
class FpEllipse(_Ellipse):
    layer: str = "F.SilkS"
    stroke: Stroke = field(default_factory=Stroke)
    fill: FillType = FillType.NO
    locked: bool = False
    uuid: str | None = None

    @property
    def is_filled(self) -> bool:
        return self.fill in (FillType.SOLID, FillType.YES)


@dataclass
class FpEllipseArc(_Ellipse):
    start_angle: float = 0.0
    end_angle: float = 90.0
    layer: str = "F.SilkS"
    stroke: Stroke = field(default_factory=Stroke)
    locked: bool = False
    start_shape: object | None = field(default=None, kw_only=True)
    end_shape: object | None = field(default=None, kw_only=True)
    uuid: str | None = None


@dataclass
class FootprintDeclarations:
    """External design intent only. Never derive ties from equal pad numbers,
    ellipses from pad shapes, or global margins from individual pad settings.
    """

    constraints: list[Constraint] = field(default_factory=list)
    fp_ellipses: list[FpEllipse] = field(default_factory=list)
    fp_ellipse_arcs: list[FpEllipseArc] = field(default_factory=list)
    extruded_models: list[ExtrudedModel] = field(default_factory=list)
    net_tie_pad_groups: list[PadNameGroup] = field(default_factory=list)
    jumper_pad_groups: list[PadNameGroup] = field(default_factory=list)
    duplicate_pad_numbers_are_jumpers: bool | None = None
    height: float | None = None
    clearance: float | None = None
    zone_connect: int | None = None
    solder_mask_margin: float | None = None
    solder_paste_margin: float | None = None
    solder_paste_margin_ratio: float | None = None


DECLARATION_FIELDS = tuple(f.name for f in fields(FootprintDeclarations))


def _binding(saved):
    project = saved._library.project
    if inventory(project.manifest.parent) != project.files:
        raise ValueError("Stale footprint project")
    # Check for unsupported source records before accepting supplemental declarations.
    _ = saved._declarations
    return {
        "digest": project.digest,
        "identity": saved.identity,
        "revision": saved.revision,
        "uuid": saved.uuid,
    }


def _validate(saved, row):
    if row.height is not None and row.height < 0:
        raise ValueError("Negative footprint height")
    if row.clearance is not None and row.clearance < 0:
        raise ValueError("Negative footprint clearance")
    for ellipse in (*row.fp_ellipses, *row.fp_ellipse_arcs):
        if min(ellipse.major_radius, ellipse.minor_radius) <= 0:
            raise ValueError("Nonpositive ellipse radius")
    groups = row.net_tie_pad_groups + row.jumper_pad_groups
    if groups:
        numbers = {pad.number for pad in saved.pads if pad.number}
        for group in groups:
            if len(set(group.pad_names)) < 2 or set(group.pad_names) - numbers:
                raise ValueError("Invalid footprint pad group")


def read_declarations(saved, path):
    binding = _binding(saved)
    raw = decode(path.read_bytes())
    if (
        not isinstance(raw, dict)
        or set(raw) != {"schema", "binding", "declarations"}
        or raw["schema"] != "footprint-declarations/v1"
        or raw["binding"] != binding
    ):
        raise ValueError("Invalid footprint declarations or binding")
    data = raw["declarations"]
    if not isinstance(data, dict) or set(data) != set(DECLARATION_FIELDS):
        raise ValueError("Invalid footprint declaration fields")
    row = restore(data, FootprintDeclarations)
    _validate(saved, row)
    return row


def write_declarations(saved, path, draft):
    root = saved._library.project.manifest.parent.resolve()
    if path.is_symlink() or path.resolve().is_relative_to(root):
        raise ValueError("Write footprint declarations outside the source project")
    row = FootprintDeclarations(**{k: getattr(draft, k) for k in DECLARATION_FIELDS})
    payload = {
        "schema": "footprint-declarations/v1",
        "binding": _binding(saved),
        "declarations": encode(row),
    }
    with TemporaryDirectory(dir=path.parent) as temp:
        stage = Path(temp) / "review.json"
        stage.write_bytes(compact(payload).encode())
        if read_declarations(saved, stage) != row:
            raise ValueError("Footprint declarations changed during export")
        _publish(stage, path)
