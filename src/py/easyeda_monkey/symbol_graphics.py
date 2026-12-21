# Shapes adapted from KiCad Monkey kicad_sym_* c85d679c8de4bbba2abe9d966185f7d45cc93556.
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""Symbol geometry in document millimetres, with optional Pro source locations."""

# Preserve the upstream spelling of public signatures for inspect.signature.
# ruff: noqa: UP006, UP035, UP037
from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from html import escape
from typing import List, Tuple

from .easyeda_design import SourceLocation
from .graphic_svg import SvgRenderContext, _calc_arc_center
from .pcb_graphics import BoundingBox, Stroke
from .schematic_types import SourceBound


class SymFillType(Enum):
    NONE = "none"
    OUTLINE = "outline"
    BACKGROUND = "background"
    COLOR = "color"
    HATCH = "hatch"
    REVERSE_HATCH = "reverse_hatch"
    CROSS_HATCH = "cross_hatch"


@dataclass
class SymFill:
    type: SymFillType = SymFillType.NONE
    color: tuple[int, int, int, float] | None = None


def _style(item, ctx, *, allow_fill=True):
    fill = (
        escape(ctx.fill)
        if allow_fill and item.fill.type != SymFillType.NONE
        else "none"
    )
    width = item.stroke.width if item.stroke.width > 0 else 0.1
    return f'fill="{fill}" stroke="{escape(ctx.stroke)}" stroke-width="{width}"'


@dataclass
class _PlacedContext(SvgRenderContext):
    """Undo the symbol-axis reflection around each glyph anchor."""

    text_scale: tuple[int, int] = (1, -1)


def _text(ctx, text, x, y, size, anchor="middle", baseline="middle", angle=0.0):
    transforms = []
    if isinstance(ctx, _PlacedContext):
        sx, sy = ctx.text_scale
        transforms.append(
            f"translate({ctx.fmt(x)} {ctx.fmt(y)}) scale({sx} {sy}) translate({ctx.fmt(-x)} {ctx.fmt(-y)})"
        )
        if sx < 0:
            anchor = {"start": "end", "end": "start"}.get(anchor, anchor)
    if angle:
        transforms.append(f"rotate({-angle} {ctx.fmt(x)} {ctx.fmt(y)})")
    transform = f' transform="{" ".join(transforms)}"' if transforms else ""
    return (
        f'<text x="{ctx.fmt(x)}" y="{ctx.fmt(y)}" font-size="{ctx.fmt(size)}" '
        f'text-anchor="{anchor}" dominant-baseline="{baseline}"{transform}>{escape(str(text), quote=False)}</text>'
    )


@dataclass(kw_only=True)
class _Item(SourceBound):
    source: SourceLocation | None = field(default=None, compare=False, repr=False)
    custom_properties: dict[str, str] = field(default_factory=dict)


@dataclass(kw_only=True)
class _Open(_Item):
    start_shape: object | None = None
    end_shape: object | None = None


@dataclass
class SymArc(_Open):
    start_x: float
    start_y: float
    mid_x: float
    mid_y: float
    end_x: float
    end_y: float
    stroke: Stroke = field(default_factory=Stroke)
    fill: SymFill = field(default_factory=SymFill)
    uuid: str | None = None

    def to_svg(self, ctx: SvgRenderContext | None = None) -> list[str]:
        ctx = ctx or SvgRenderContext()
        f = ctx.fmt
        d = f"M {f(self.start_x)} {f(self.start_y)} "
        if self.source is None:
            # Standalone upstream fragments treat the middle point as a control.
            d += f"Q {f(self.mid_x)} {f(self.mid_y)} "
        else:
            # Pro's refer point lies on the circle, not on the control polygon.
            a, b = self.start_x - self.mid_x, self.start_y - self.mid_y
            c, e = self.end_x - self.mid_x, self.end_y - self.mid_y
            center, r = _calc_arc_center(
                (self.start_x, self.start_y),
                (self.mid_x, self.mid_y),
                (self.end_x, self.end_y),
            )
            if center is None:
                raise ValueError(f"Collinear symbol arc at {self.source}")
            d += f"A {f(r)} {f(r)} 0 {int(a * c + b * e > 0)} {int(b * c - a * e > 0)} "
        d += f"{f(self.end_x)} {f(self.end_y)}"
        return [f'<path d="{d}" {_style(self, ctx)}/>']

    def get_bounds(self) -> "BoundingBox":
        return BoundingBox.from_points(
            [
                (self.start_x, self.start_y),
                (self.mid_x, self.mid_y),
                (self.end_x, self.end_y),
            ]
        )


@dataclass
class SymCircle(_Item):
    center_x: float
    center_y: float
    radius: float
    stroke: Stroke = field(default_factory=Stroke)
    fill: SymFill = field(default_factory=SymFill)
    uuid: str | None = None

    def to_svg(self, ctx: SvgRenderContext | None = None) -> list[str]:
        ctx = ctx or SvgRenderContext()
        return [
            f'<circle cx="{ctx.fmt(self.center_x)}" cy="{ctx.fmt(self.center_y)}" r="{ctx.fmt(self.radius)}" {_style(self, ctx)}/>'
        ]

    def get_bounds(self) -> "BoundingBox":
        return BoundingBox.from_points(
            [
                (self.center_x - self.radius, self.center_y - self.radius),
                (self.center_x + self.radius, self.center_y + self.radius),
            ]
        )


@dataclass
class SymRectangle(_Item):
    start_x: float
    start_y: float
    end_x: float
    end_y: float
    stroke: Stroke = field(default_factory=Stroke)
    fill: SymFill = field(default_factory=SymFill)
    uuid: str | None = None

    def to_svg(self, ctx: SvgRenderContext | None = None) -> list[str]:
        ctx = ctx or SvgRenderContext()
        x, y = min(self.start_x, self.end_x), min(self.start_y, self.end_y)
        w, h = abs(self.end_x - self.start_x), abs(self.end_y - self.start_y)
        return [
            f'<rect x="{ctx.fmt(x)}" y="{ctx.fmt(y)}" width="{ctx.fmt(w)}" height="{ctx.fmt(h)}" {_style(self, ctx)}/>'
        ]

    def get_bounds(self) -> "BoundingBox":
        return BoundingBox.from_points(
            [(self.start_x, self.start_y), (self.end_x, self.end_y)]
        )


@dataclass
class _ControlPoints(_Open):
    points: List[Tuple[float, float]] = field(default_factory=list)
    stroke: Stroke = field(default_factory=Stroke)
    fill: SymFill = field(default_factory=SymFill)
    uuid: str | None = None

    def get_bounds(self) -> "BoundingBox":
        return BoundingBox.from_points(self.points)


class SymPolyline(_ControlPoints):
    """A polyline with explicit closure, if present in the source."""

    def to_svg(self, ctx: SvgRenderContext | None = None) -> list[str]:
        if not self.points:
            return []
        ctx = ctx or SvgRenderContext()
        points = " ".join(f"{ctx.fmt(x)},{ctx.fmt(y)}" for x, y in self.points)
        filled = self.fill.type != SymFillType.NONE and len(self.points) >= 3
        tag = "polygon" if filled else "polyline"
        return [f'<{tag} points="{points}" {_style(self, ctx, allow_fill=filled)}/>']


class SymBezier(_ControlPoints):
    """An independent Bézier whose bounds use the upstream control polygon."""

    def to_svg(self, ctx: SvgRenderContext | None = None) -> list[str]:
        if len(self.points) < 2:
            return []
        ctx = ctx or SvgRenderContext()
        points = [f"{ctx.fmt(x)} {ctx.fmt(y)}" for x, y in self.points]
        op = {4: " C ", 3: " Q "}.get(len(points), " L ")
        separator = " L " if op == " L " else ", "
        d = "M " + points[0] + op + separator.join(points[1:])
        return [f'<path d="{d}" {_style(self, ctx)}/>']


@dataclass
class SymText(_Item):
    text: str
    at_x: float = 0.0
    at_y: float = 0.0
    at_angle: float = 0.0
    effects: object | None = None
    hide: bool = False
    uuid: str | None = None
    font_size: float = field(default=1.27, kw_only=True)
    origin: str = field(default="CENTER_MIDDLE", kw_only=True)

    def to_svg(self, ctx: SvgRenderContext | None = None) -> list[str]:
        ctx = ctx or SvgRenderContext()
        font = getattr(self.effects, "font", None)
        size = font.size_y if font else self.font_size
        anchor = baseline = "middle"
        if self.source is not None:
            if self.hide:
                return []
            horizontal, vertical = self.origin.split("_")
            anchor = {"LEFT": "start", "CENTER": "middle", "RIGHT": "end"}[horizontal]
            baseline = {
                "TOP": "text-before-edge",
                "MIDDLE": "middle",
                "BOTTOM": "text-after-edge",
            }[vertical]
        return [
            _text(
                ctx,
                self.text,
                self.at_x,
                self.at_y,
                size,
                anchor,
                baseline,
                self.at_angle,
            )
        ]

    def get_bounds(self) -> "BoundingBox":
        font = getattr(self.effects, "font", None)
        height = font.size_y if font else self.font_size
        width = len(self.text or "X") * height * 0.7
        return BoundingBox(
            self.at_x - width / 2,
            self.at_y - height / 2,
            self.at_x + width / 2,
            self.at_y + height / 2,
        )


@dataclass
class SymTextBox(_Item):
    text: str
    at_x: float = 0.0
    at_y: float = 0.0
    at_angle: float = 0.0
    size_x: float = 10.0
    size_y: float = 5.0
    stroke: Stroke = field(default_factory=Stroke)
    fill: SymFill = field(default_factory=SymFill)
    effects: object | None = None
    uuid: str | None = None

    def to_svg(self, ctx: SvgRenderContext | None = None) -> list[str]:
        ctx = ctx or SvgRenderContext()
        font = getattr(self.effects, "font", None)
        size = font.size_y if font else 1.27
        x, y = self.at_x, self.at_y
        w, h = self.size_x, self.size_y
        return [
            f'<rect x="{ctx.fmt(x)}" y="{ctx.fmt(y)}" width="{ctx.fmt(w)}" height="{ctx.fmt(h)}" {_style(self, ctx)}/>',
            _text(ctx, self.text, x + w / 2, y + h / 2, size),
        ]

    def get_bounds(self) -> "BoundingBox":
        return BoundingBox.from_points(
            [(self.at_x, self.at_y), (self.at_x + self.size_x, self.at_y + self.size_y)]
        )


# Ellipse sampling adapted from kicad_ellipse_math.py at the revision above.
def _normalize_ellipse_params(
    major_r: float,
    minor_r: float,
    rot_deg: float,
    start_deg: float | None = None,
    end_deg: float | None = None,
) -> tuple[float, float, float, float | None, float | None]:
    a = abs(float(major_r))
    b = abs(float(minor_r))
    rot = float(rot_deg)
    s = None if start_deg is None else float(start_deg)
    e = None if end_deg is None else float(end_deg)
    if a < b:
        a, b = b, a
        rot += 90.0
        if s is not None:
            s -= 90.0
        if e is not None:
            e -= 90.0
    return a, b, rot, s, e


def _sample_ellipse_points_mm(
    cx: float,
    cy: float,
    major_r: float,
    minor_r: float,
    rot_deg: float,
    start_deg: float | None = None,
    end_deg: float | None = None,
    *,
    max_error_mm: float = 0.005,
    min_segments: int = 32,
    close: bool = True,
) -> list[tuple[float, float]]:
    """Sample a KiCad Y-down ellipse or elliptical arc into polyline points (mm).

    Follows KiCad ``ELLIPSE::Evaluate(t)``:
        lx = a * cos(t), ly = b * sin(t)
        pt = center + R(rot_deg) * (lx, ly)
    where ``t`` is eccentric anomaly in degrees and ``rot_deg`` is clockwise in Y-down.
    """
    a, b, rot, s_deg, e_deg = _normalize_ellipse_params(
        major_r, minor_r, rot_deg, start_deg, end_deg
    )
    if a <= 1e-12 and b <= 1e-12:
        return [(cx, cy)]

    is_arc = s_deg is not None and e_deg is not None
    if is_arc:
        assert s_deg is not None and e_deg is not None
        sweep_deg = (e_deg - s_deg) % 360.0
        if sweep_deg <= 1e-9:
            sweep_deg = 360.0
        t0 = math.radians(s_deg)
        sweep_rad = math.radians(sweep_deg)
    else:
        t0 = 0.0
        sweep_rad = 2.0 * math.pi

    # Adaptive segment count based on chord sagitta error <= max_error_mm
    r_max = max(a, b)
    if r_max > max_error_mm > 0.0:
        dtheta = 2.0 * math.acos(max(-1.0, min(1.0, 1.0 - max_error_mm / r_max)))
        adaptive = math.ceil(sweep_rad / max(dtheta, 1e-4))
    else:
        adaptive = min_segments
    segs = max(
        min_segments
        if not is_arc
        else max(16, int(min_segments * sweep_rad / (2.0 * math.pi))),
        min(adaptive, 256),
    )

    rot_rad = math.radians(rot)
    cr = math.cos(rot_rad)
    sr = math.sin(rot_rad)

    pts: list[tuple[float, float]] = []
    count = segs + 1
    for i in range(count):
        if not is_arc and i == segs:
            if close and pts:
                pts.append(pts[0])
            break
        t = t0 + sweep_rad * (i / segs)
        lx = a * math.cos(t)
        ly = b * math.sin(t)
        wx = cx + lx * cr - ly * sr
        wy = cy + lx * sr + ly * cr
        pts.append((wx, wy))
    return pts


@dataclass
class _Ellipse(_Item):
    center_x: float
    center_y: float
    major_radius: float
    minor_radius: float
    rotation_angle: float = 0.0

    def _points(self):
        arc = isinstance(self, SymEllipseArc)
        points = _sample_ellipse_points_mm(
            self.center_x,
            -self.center_y if arc else self.center_y,
            self.major_radius,
            self.minor_radius,
            self.rotation_angle if arc else -self.rotation_angle,
            self.start_angle if arc else None,
            self.end_angle if arc else None,
            max_error_mm=0.02,
            min_segments=48,
        )
        return [(x, -y) for x, y in points] if arc else points

    def get_bounds(self) -> "BoundingBox":
        return BoundingBox.from_points(self._points())

    def to_svg(self, ctx: SvgRenderContext | None = None) -> list[str]:
        ctx = ctx or SvgRenderContext()
        points = " ".join(f"{ctx.fmt(x)},{ctx.fmt(y)}" for x, y in self._points())
        return [f'<polyline points="{points}" {_style(self, ctx)}/>']


@dataclass
class SymEllipse(_Ellipse):
    stroke: Stroke = field(default_factory=Stroke)
    fill: SymFill = field(default_factory=SymFill)
    private: bool = False
    uuid: str | None = None


@dataclass
class SymEllipseArc(_Ellipse):
    start_angle: float = 0.0
    end_angle: float = 90.0
    stroke: Stroke = field(default_factory=Stroke)
    fill: SymFill = field(default_factory=SymFill)
    private: bool = False
    uuid: str | None = None
