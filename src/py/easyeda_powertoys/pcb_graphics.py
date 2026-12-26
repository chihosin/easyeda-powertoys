# Graphic and bounds interfaces adapted from KiCad Monkey kicad_geometry,
# kicad_primitives, kicad_base, kicad_pcb_graphics, kicad_pcb_polygon_ops,
# kicad_pcb_shape_bounds and kicad_pcb_gr_* at c85d679c8de4bbba2abe9d966185f7d45cc93556.
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""Board graphics in document millimetres, Y down. Sweeps are native CCW degrees."""

# Public type spelling follows the reference inspect.signature contract.
# ruff: noqa: UP006, UP035, UP037, UP045
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, List, Optional, Tuple

if TYPE_CHECKING:
    from .schematic_types import LineEnding

from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from enum import Enum
from itertools import pairwise

from .easyeda_design import SourceLocation
from .eprj3 import Atom
from .fab.paths import MIL, Path, Pose, Vertex, bounds, native_path

Point = tuple[float, float]


@dataclass(slots=True)
class BoundingBox:
    """Axis-aligned bounds. An empty box can accumulate points or other boxes."""

    min_x: float = math.inf
    min_y: float = math.inf
    max_x: float = -math.inf
    max_y: float = -math.inf

    @staticmethod
    def from_points(points: List[Point]) -> BoundingBox:
        box = BoundingBox()
        for point in points:
            box.expand(point)
        return box

    def is_valid(self) -> bool:
        return self.min_x <= self.max_x and self.min_y <= self.max_y

    @property
    def is_empty(self) -> bool:
        return self.min_x == math.inf

    def get_width(self) -> float:
        return self.max_x - self.min_x if self.is_valid() else 0.0

    def get_height(self) -> float:
        return self.max_y - self.min_y if self.is_valid() else 0.0

    def get_center(self) -> Point:
        return (self.min_x + self.max_x) / 2, (self.min_y + self.max_y) / 2

    width = property(get_width)
    height = property(get_height)
    center = property(get_center)

    def expand(self, point: Point) -> None:
        x, y = point
        self.min_x = min(self.min_x, x)
        self.min_y = min(self.min_y, y)
        self.max_x = max(self.max_x, x)
        self.max_y = max(self.max_y, y)

    def expand_by(self, margin: float) -> BoundingBox:
        return self.expand_by_xy(margin, margin)

    def expand_by_xy(self, margin_x: float, margin_y: float) -> BoundingBox:
        return BoundingBox(
            self.min_x - margin_x,
            self.min_y - margin_y,
            self.max_x + margin_x,
            self.max_y + margin_y,
        )

    def merge(self, other: BoundingBox) -> None:
        if other.is_valid():
            self.expand((other.min_x, other.min_y))
            self.expand((other.max_x, other.max_y))

    def union(self, other: BoundingBox) -> BoundingBox:
        return BoundingBox(
            min(self.min_x, other.min_x),
            min(self.min_y, other.min_y),
            max(self.max_x, other.max_x),
            max(self.max_y, other.max_y),
        )


def arc_midpoint(start: Point, end: Point, angle: float) -> Point:
    """Offset the chord midpoint by the signed sagitta, including major arcs."""
    if not 0 < abs(angle) < 360 or start == end:
        raise ValueError("Invalid arc sweep or zero chord")
    x, y = start
    dx, dy = end[0] - x, end[1] - y
    factor = math.tan(math.radians(angle) / 4) / 2
    return x + dx / 2 - dy * factor, y + dy / 2 + dx * factor


class StrokeType(Enum):
    SOLID = "solid"
    DASH = "dash"
    DOT = "dot"
    DASH_DOT = "dash_dot"
    DASH_DOT_DOT = "dash_dot_dot"
    DEFAULT = "default"


class FillType(Enum):
    NONE = "none"
    SOLID = "solid"
    YES = "yes"
    NO = "no"


@dataclass
class Stroke:
    width: float = 0.0
    type: StrokeType = StrokeType.DEFAULT
    color: tuple[int, int, int, float] | None = None


@dataclass(kw_only=True)
class _Graphic:
    source: SourceLocation | None = field(default=None, repr=False, compare=False)
    custom_properties: dict[str, str] = field(default_factory=dict)


class _Stroked(_Graphic):
    stroke: Stroke

    @property
    def width(self) -> float:
        return self.stroke.width

    def _bounds(self, path: Path) -> BoundingBox:
        return BoundingBox(*bounds([path])).expand_by(max(0, self.width) / 2)


class _Endpoints(_Stroked):
    start_x: float
    start_y: float
    end_x: float
    end_y: float

    @property
    def start(self) -> tuple[float, float]:
        return self.start_x, self.start_y

    @property
    def end(self) -> tuple[float, float]:
        return self.end_x, self.end_y

    def get_bounds(self) -> "BoundingBox":
        return self._bounds((Vertex(*self.start), Vertex(*self.end)))


@dataclass
class GrLine(_Endpoints):
    start_x: float
    start_y: float
    end_x: float
    end_y: float
    angle: float = 0.0
    layer: str = "Edge.Cuts"
    stroke: Stroke = field(default_factory=Stroke)
    locked: bool = field(default=False, kw_only=True)
    uuid: Optional[str] = None
    start_shape: Optional[LineEnding] = field(default=None, kw_only=True)
    end_shape: Optional[LineEnding] = field(default=None, kw_only=True)

    def to_svg(self, *args: Any, **kwargs: Any) -> Any:
        """Return a filled path representing this graphic stroke, in mm."""
        from .graphic_svg import graphic_path

        return graphic_path(self, *args, **kwargs)


@dataclass
class GrArc(_Endpoints):
    start_x: float
    start_y: float
    mid_x: float
    mid_y: float
    end_x: float
    end_y: float
    layer: str = "Edge.Cuts"
    stroke: Stroke = field(default_factory=Stroke)
    locked: bool = field(default=False, kw_only=True)
    uuid: Optional[str] = None
    start_shape: Optional[LineEnding] = field(default=None, kw_only=True)
    end_shape: Optional[LineEnding] = field(default=None, kw_only=True)

    def to_svg(self, *args: Any, **kwargs: Any) -> Any:
        """Return a filled path representing this graphic stroke, in mm."""
        from .graphic_svg import graphic_path

        return graphic_path(self, *args, **kwargs)

    @property
    def mid(self) -> tuple[float, float]:
        return self.mid_x, self.mid_y

    def get_bounds(self) -> "BoundingBox":
        # The turn between the two chords is half the arc sweep.
        u = complex(*self.mid) - complex(*self.start)
        v = complex(*self.end) - complex(*self.mid)
        turn = u * v.conjugate()
        if abs(2 * turn.imag) < 1e-10:
            return super().get_bounds()
        sweep = 2 * math.degrees(math.atan2(turn.imag, turn.real))
        return self._bounds((Vertex(*self.start), Vertex(*self.end, sweep)))


@dataclass
class GrRect(_Endpoints):
    start_x: float
    start_y: float
    end_x: float
    end_y: float
    layer: str = "Edge.Cuts"
    stroke: Stroke = field(default_factory=Stroke)
    fill: FillType = FillType.NO
    locked: bool = field(default=False, kw_only=True)
    uuid: Optional[str] = None


@dataclass
class GrCircle(_Stroked):
    center_x: float
    center_y: float
    end_x: float
    end_y: float
    layer: str = "Edge.Cuts"
    stroke: Stroke = field(default_factory=Stroke)
    fill: FillType = FillType.NO
    locked: bool = False
    uuid: Optional[str] = None

    @property
    def center(self) -> Point:
        return self.center_x, self.center_y

    @property
    def radius(self) -> float:
        return math.dist(self.center, (self.end_x, self.end_y))

    def get_bounds(self) -> "BoundingBox":
        return BoundingBox.from_points([self.center]).expand_by(
            self.radius + max(0, self.width) / 2
        )


@dataclass
class GrPoly(_Stroked):
    points: List[Tuple[float, float]] = field(default_factory=list)
    pts_segments: list = field(default_factory=list)
    layer: str = "Edge.Cuts"
    stroke: Stroke = field(default_factory=Stroke)
    fill: FillType = FillType.NO
    locked: bool = field(default=False, kw_only=True)
    uuid: Optional[str] = None
    sweeps: tuple[float, ...] = field(default=(), kw_only=True)

    def get_bounds(self) -> "BoundingBox":
        if self.sweeps:
            path = tuple(
                Vertex(*p, angle)
                for p, angle in zip(self.points, self.sweeps, strict=True)
            )
            return self._bounds(path)
        return BoundingBox.from_points(self.points).expand_by(max(0, self.width) / 2)


@dataclass
class GrText(_Graphic):
    """Silkscreen label. Bounds use the same glyphs as the saved board artwork."""

    text: str
    at_x: float
    at_y: float
    at_angle: float = 0.0
    layer: str = "F.SilkS"
    knockout: bool = False
    locked: bool = field(default=False, kw_only=True)
    uuid: Optional[str] = None
    mirror: bool = field(default=False, kw_only=True)
    origin: str = field(default="CENTER_MIDDLE", kw_only=True)
    font_size: float = field(default=1.27, kw_only=True)
    font_family: str = field(default="default", kw_only=True)
    bold: bool = field(default=False, kw_only=True)
    stroke_width: float = field(default=0.0, kw_only=True)
    italic: bool = field(default=False, kw_only=True)

    @property
    def is_mirrored(self) -> bool:
        return self.mirror

    def get_bounds(self) -> "BoundingBox":
        from .fab.text import strokes

        if self.knockout:
            raise ValueError(f"Reverse text at {self.source}")
        paths = strokes(
            self.text,
            self.origin,
            self.font_size / MIL,
            mirror=self.is_mirrored,
            italic=self.italic,
            family=self.font_family,
            pose=Pose(self.at_x, self.at_y, self.at_angle),
        )
        if not paths:
            return BoundingBox()
        return BoundingBox(*bounds(paths)).expand_by(self.stroke_width / 2)


@dataclass
class GrCurve(_Stroked):
    """Cubic Bezier source geometry. Pro paths with unknown opcodes are rejected."""

    points: List[Tuple[float, float]] = field(default_factory=list)
    layer: str = "F.SilkS"
    stroke: Stroke = field(default_factory=Stroke)
    uuid: Optional[str] = None
    locked: bool = field(default=False, kw_only=True)
    start_shape: Optional[LineEnding] = field(default=None, kw_only=True)
    end_shape: Optional[LineEnding] = field(default=None, kw_only=True)

    @property
    def p0(self) -> Point | None:
        return self.points[0] if self.points else None

    @property
    def p1(self) -> Point | None:
        return self.points[1] if len(self.points) > 1 else None

    @property
    def p2(self) -> Point | None:
        return self.points[2] if len(self.points) > 2 else None

    @property
    def p3(self) -> Point | None:
        return self.points[3] if len(self.points) > 3 else None

    def to_polyline(self, error: float = 0.005) -> list[Point]:
        if len(self.points) != 4:
            return []
        if not math.isfinite(error) or error <= 0:
            raise ValueError("Expected a finite positive Bezier tolerance")
        points = [self.points[0]]
        _subdivide_bezier(*self.points, error * error, points)
        points.append(self.points[3])
        return points

    def get_bounds(self) -> "BoundingBox":
        box = BoundingBox.from_points(self.to_polyline() or self.points)
        return box.expand_by(max(0, self.width) / 2) if box.is_valid() else box


def _subdivide_bezier(
    p0: Point, p1: Point, p2: Point, p3: Point, error_sq: float, points: list[Point]
) -> None:
    """Recursively subdivide bezier curve."""
    # Check if curve is flat enough
    # Use distance from control points to line p0-p3
    dx = p3[0] - p0[0]
    dy = p3[1] - p0[1]
    len_sq = dx * dx + dy * dy

    if len_sq < 1e-10:
        return

    # Distance from p1 to line
    d1 = abs((p1[0] - p0[0]) * dy - (p1[1] - p0[1]) * dx)
    d2 = abs((p2[0] - p0[0]) * dy - (p2[1] - p0[1]) * dx)

    max_d_sq = max(d1 * d1, d2 * d2) / len_sq

    if max_d_sq <= error_sq:
        return

    # Subdivide
    m01 = ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2)
    m12 = ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)
    m23 = ((p2[0] + p3[0]) / 2, (p2[1] + p3[1]) / 2)

    m012 = ((m01[0] + m12[0]) / 2, (m01[1] + m12[1]) / 2)
    m123 = ((m12[0] + m23[0]) / 2, (m12[1] + m23[1]) / 2)

    mid = ((m012[0] + m123[0]) / 2, (m012[1] + m123[1]) / 2)

    _subdivide_bezier(p0, m01, m012, mid, error_sq, points)
    points.append(mid)
    _subdivide_bezier(mid, m123, m23, p3, error_sq, points)


@dataclass
class _TextFont:
    face: str | None = None
    size_x: float = 1.27
    size_y: float = 1.27
    thickness: float | None = None
    bold: bool = False
    italic: bool = False


@dataclass
class _TextEffects:
    font: _TextFont = field(default_factory=_TextFont)
    justify: list[str] | None = None
    hide: bool = False


class _TextStyle:
    """The effects.justify tokens are independent of layer selection."""

    effects: _TextEffects | None

    def _alignment(self, first, second):
        justify = self.effects.justify if self.effects else None
        return next((x for x in (first, second) if x in (justify or ())), "center")

    @property
    def is_mirrored(self) -> bool:
        return bool(self.effects and "mirror" in (self.effects.justify or ()))

    @property
    def h_align(self) -> str:
        return self._alignment("left", "right")

    @property
    def v_align(self) -> str:
        return self._alignment("top", "bottom")


@dataclass
class GrTextBox(_Graphic, _TextStyle):
    """KiCad board text-box geometry. No equivalent Pro STRING is assumed."""

    text: str = ""
    start_x: float = 0.0
    start_y: float = 0.0
    end_x: float = 0.0
    end_y: float = 0.0
    margins: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    angle: float = 0.0
    polygon_points: list[Point] | None = None
    layer: str = "F.SilkS"
    locked: bool = False
    effects: _TextEffects | None = None
    stroke: Stroke | None = None
    border: bool | None = None
    knockout: bool | None = None
    render_cache: object | None = None
    uuid: Optional[str] = None

    @property
    def font(self) -> _TextFont:
        return self.effects.font if self.effects else _TextFont()

    @property
    def h_align(self) -> str:
        return super().h_align if self.effects else "left"

    def get_bounds(self) -> "BoundingBox":
        width = self.stroke.width if self.stroke else 0.12
        return BoundingBox.from_points(
            ((self.start_x, self.start_y), (self.end_x, self.end_y))
        ).expand_by(width / 2)


Graphic = GrLine | GrArc | GrCircle | GrRect | GrPoly | GrText | GrTextBox | GrCurve


UNSUPPORTED_GRAPHICS = frozenset(
    {"CURVE", "BEZIER", "TEXT_BOX", "TEXTBOX", "ELLIPSE", "ELLIPSE_ARC"}
)


def _cubic_path(part, common):
    """Decode Pro POLY command groups without tessellating cubic controls."""
    if any(
        type(token) not in (int, float) or not math.isfinite(token)
        for token in part
        if not isinstance(token, str)
    ):
        raise ValueError("Invalid path coordinate")
    start = Pose().point(*part[:2])[:2]
    i = 2
    op = None
    while i < len(part):
        if isinstance(part[i], str):
            op = part[i]
            i += 1
        if op == "C":
            points = [start]
            for _ in range(3):
                points.append(Pose().point(part[i], part[i + 1])[:2])
                i += 2
            yield GrCurve(points, **common)
            start = points[-1]
        elif op in ("L", "ARC", "CARC"):
            angle = None
            if op != "L":
                angle = part[i]
                i += 1
                op = "L"
            end = Pose().point(part[i], part[i + 1])[:2]
            i += 2
            if angle is not None:
                yield GrArc(*start, *arc_midpoint(start, end, angle), *end, **common)
            elif start != end:
                yield GrLine(*start, *end, **common)
            start = end
        else:
            raise ValueError("Unsupported path operator")


def graphics(atom: Atom, layer: str, source: SourceLocation) -> Iterator[Graphic]:
    """Expand one board record, retaining its native ID and ordered subpaths."""
    if atom.key[1] in UNSUPPORTED_GRAPHICS:
        raise ValueError(f"Unsupported native graphic {atom.key[1]} at {source}")
    items = list(_read_graphics(atom, layer, source))
    if len(items) > 1:
        for index, item in enumerate(items):
            item.source = replace(source, part_index=index)
    yield from items


def _read_graphics(atom: Atom, layer: str, source: SourceLocation) -> Iterator[Graphic]:
    row = atom.body
    kind = atom.key[1]
    if not row or kind not in {"STRING", "POLY", "FILL", "LINE", "ARC"}:
        return
    common = {
        "layer": layer,
        "source": source,
        "uuid": source.record_id,
        "locked": row.get("locked", False),
    }
    if kind == "STRING":
        yield GrText(
            row["text"],
            row["x"] * MIL,
            -row["y"] * MIL,
            row.get("angle", 0),
            knockout=row.get("reverse", False),
            mirror=row.get("mirror", False),
            origin=row.get("origin", "CENTER_MIDDLE"),
            font_size=row.get("fontSize", 50) * MIL,
            font_family=row.get("fontFamily", "default"),
            bold=bool(row.get("bold")),
            italic=row.get("italic", False),
            stroke_width=row.get("strokeWidth", 0)
            * MIL
            * (1.5 if row.get("bold") else 1),
            **common,
        )
        return

    common["stroke"] = Stroke(row.get("width", 0) * MIL)
    if kind in {"LINE", "ARC"}:
        op = ["L"] if kind == "LINE" else ["ARC", row["angle"]]
        raw = [row["startX"], row["startY"], *op, row["endX"], row["endY"]]
    else:
        raw = row["path"]
    if kind == "FILL" and row.get("fillStyle", "SOLID") != "SOLID":
        raise ValueError(f"Unsupported fill at {source}")
    fill = FillType.SOLID if kind == "FILL" else FillType.NO
    for part in raw if raw and isinstance(raw[0], list) else [raw]:
        try:
            if kind == "POLY" and "C" in part:
                yield from _cubic_path(part, common)
                continue
            if "CARC" in part:
                part = ["ARC" if token == "CARC" else token for token in part]
            path = native_path(part)
        except (IndexError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"Invalid graphic at {source}: {exc}") from exc
        if part[0] == "CIRCLE":
            _, x, y, r = part
            yield GrCircle(
                x * MIL,
                -y * MIL,
                (x + r) * MIL,
                -y * MIL,
                fill=fill,
                **common,
            )
        elif part[0] == "R" and not part[-1] and part[5] % 90 == 0:
            yield GrRect(*path[0][:2], *path[2][:2], fill=fill, **common)
        elif kind == "FILL":
            yield GrPoly(
                [v[:2] for v in path],
                fill=fill,
                sweeps=tuple(v.angle for v in path)
                if any(v.angle for v in path)
                else (),
                **common,
            )
        else:
            for start, end in pairwise(path):
                a, b = start[:2], end[:2]
                if end.angle:
                    mid = arc_midpoint(a, b, end.angle)
                    yield GrArc(*a, *mid, *b, **common)
                else:
                    yield GrLine(*a, *b, **common)
