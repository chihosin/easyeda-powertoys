# Adapted from KiCad Monkey kicad_geometry, kicad_pcb_polygon_ops,
# kicad_pcb_routing, kicad_pad, kicad_pcb_zone, kicad_pcb_footprint,
# kicad_fp_* and kicad_pcb_gr_* at c85d679c8de4bbba2abe9d966185f7d45cc93556.
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""Millimetre SVG fragments, not a complete board plot. No fabrication clipping."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from html import escape

Point = tuple[float, float]
Contour = list[Point]
DEFAULT_ERROR_MM = 0.005
MIN_SEGCOUNT_FOR_CIRCLE = 8


@dataclass(slots=True)
class SvgRenderContext:
    """Layer filter and styles for per-object SVG, in document millimetres."""

    offset_x: float = 0.0
    offset_y: float = 0.0
    rotation: float = 0.0
    layers: list[str] | None = None
    fill: str = "#000000"
    stroke: str = "#000000"
    black_and_white: bool = True
    arc_error_mm: float = DEFAULT_ERROR_MM
    precision: int = 4

    def with_offset(self, dx: float, dy: float) -> SvgRenderContext:
        return self.with_transform(dx, dy, 0)

    def with_rotation(self, angle_deg: float) -> SvgRenderContext:
        return self.with_transform(0, 0, angle_deg)

    def with_transform(
        self, dx: float, dy: float, angle_deg: float
    ) -> SvgRenderContext:
        return replace(
            self,
            offset_x=self.offset_x + dx,
            offset_y=self.offset_y + dy,
            rotation=self.rotation + angle_deg,
        )

    def layer_visible(self, layer: str) -> bool:
        return self.layers is None or layer in self.layers

    def fmt(self, value: float) -> str:
        if not math.isfinite(value):
            raise ValueError("Non-finite SVG coordinate")
        return f"{value:.{self.precision}f}"


def _segment_count(radius, error, arc_angle_deg=360.0, *, round_up=False):
    relative = max(1e-6, abs(error)) / max(1e-6, abs(radius))
    increment = min(45.0, (180.0 / math.pi) * math.acos(max(-1.0, 1.0 - relative)) * 2)
    return (
        max(2, (math.ceil if round_up else round)(abs(arc_angle_deg) / increment))
        if increment
        else MIN_SEGCOUNT_FOR_CIRCLE
    )


def _circle_to_polygon(
    center: Point,
    radius: float,
    error: float = DEFAULT_ERROR_MM,
    min_segments: int = MIN_SEGCOUNT_FOR_CIRCLE,
) -> Contour:
    if radius <= 0:
        return []
    num_segs = _segment_count(radius, error, 360.0)
    num_segs = max(min_segments, num_segs)
    num_segs = (num_segs + 7) // 8 * 8
    points = []
    delta = 2.0 * math.pi / num_segs
    for i in range(num_segs):
        angle = delta / 2 + i * delta
        x = center[0] + radius * math.cos(angle)
        y = center[1] + radius * math.sin(angle)
        points.append((x, y))
    return points


def _oval_to_polygon(
    start: Point,
    end: Point,
    width: float,
    error: float = DEFAULT_ERROR_MM,
    min_segments: int = MIN_SEGCOUNT_FOR_CIRCLE,
) -> Contour:
    if width <= 0:
        return []
    radius = width / 2.0
    num_segs = _segment_count(radius, error, 360.0)
    num_segs = max(min_segments, num_segs)
    num_segs = (num_segs + 7) // 8 * 8
    half_segs = num_segs // 2
    delta = math.pi / half_segs
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    seg_len = math.sqrt(dx * dx + dy * dy)
    if seg_len < 1e-10:
        return _circle_to_polygon(start, radius, error, min_segments)
    ux = dx / seg_len
    uy = dy / seg_len
    px = -uy
    py = ux
    points = []
    for i in range(half_segs + 1):
        angle = -math.pi / 2 + i * delta
        rx = math.cos(angle)
        ry = math.sin(angle)
        x = end[0] + radius * (rx * ux + ry * px)
        y = end[1] + radius * (rx * uy + ry * py)
        points.append((x, y))
    for i in range(half_segs + 1):
        angle = math.pi / 2 + i * delta
        rx = math.cos(angle)
        ry = math.sin(angle)
        x = start[0] + radius * (rx * ux + ry * px)
        y = start[1] + radius * (rx * uy + ry * py)
        points.append((x, y))
    return points


def _arc_to_polygon(
    start: Point, mid: Point, end: Point, width: float, error: float = DEFAULT_ERROR_MM
) -> Contour:
    center, radius = _calc_arc_center(start, mid, end)
    if center is None or radius <= 0:
        return _oval_to_polygon(start, end, width, error)
    start_angle = math.atan2(start[1] - center[1], start[0] - center[0])
    mid_angle = math.atan2(mid[1] - center[1], mid[0] - center[0])
    end_angle = math.atan2(end[1] - center[1], end[0] - center[0])
    arc_angle = _normalize_angle(end_angle - start_angle)
    mid_offset = _normalize_angle(mid_angle - start_angle)
    if arc_angle >= 0:
        if mid_offset < 0 or mid_offset > arc_angle:
            arc_angle = arc_angle - 2 * math.pi
    elif mid_offset > 0 or mid_offset < arc_angle:
        arc_angle = arc_angle + 2 * math.pi
    half_width = width / 2.0
    outer_radius = radius + half_width
    inner_radius = radius - half_width
    arc_len_deg = abs(math.degrees(arc_angle))
    num_segs = _segment_count(outer_radius, error, arc_len_deg, round_up=True)
    num_segs = max(8, num_segs)
    delta = arc_angle / num_segs
    points = []
    for i in range(num_segs + 1):
        angle = start_angle + i * delta
        x = center[0] + outer_radius * math.cos(angle)
        y = center[1] + outer_radius * math.sin(angle)
        points.append((x, y))
    if inner_radius <= 0 or (
        abs(arc_angle) > math.pi and math.dist(start, end) < width
    ):
        raise ValueError("Overlapping graphic arc caps require a board plot")
    # Match each cap to the radial endpoints, travelling in the same direction
    # as the outer arc. Using the tangent as the starting radius crosses the path.
    cap_segs = max(
        4, math.ceil(_segment_count(half_width, error, round_up=True) / 4) * 2
    )
    cap_delta = math.copysign(math.pi / cap_segs, arc_angle)

    def cap(point, angle):
        for i in range(1, cap_segs):
            t = angle + i * cap_delta
            points.append(
                (
                    point[0] + half_width * math.cos(t),
                    point[1] + half_width * math.sin(t),
                )
            )

    cap(end, end_angle)
    for i in range(num_segs + 1):
        angle = start_angle + arc_angle - i * delta
        points.append(
            (
                center[0] + inner_radius * math.cos(angle),
                center[1] + inner_radius * math.sin(angle),
            )
        )
    cap(start, start_angle + math.pi)
    area = 0.0
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        area += (x2 - x1) * (y2 + y1)
    if area < 0:
        points = list(reversed(points))
    return points


def _calc_arc_center(
    start: Point, mid: Point, end: Point
) -> tuple[Point | None, float]:
    ax, ay = start
    bx, by = mid
    cx, cy = end
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-10:
        return (None, 0.0)
    ux = (
        (ax * ax + ay * ay) * (by - cy)
        + (bx * bx + by * by) * (cy - ay)
        + (cx * cx + cy * cy) * (ay - by)
    ) / d
    uy = (
        (ax * ax + ay * ay) * (cx - bx)
        + (bx * bx + by * by) * (ax - cx)
        + (cx * cx + cy * cy) * (bx - ax)
    ) / d
    radius = math.sqrt((ax - ux) ** 2 + (ay - uy) ** 2)
    return ((ux, uy), radius)


def _normalize_angle(angle: float) -> float:
    while angle > math.pi:
        angle -= 2 * math.pi
    while angle < -math.pi:
        angle += 2 * math.pi
    return angle


def graphic_path(
    item, error=DEFAULT_ERROR_MM, *, fill=None, stroke=None, stroke_width=None, **attrs
) -> str:
    """A board graphic is a polygonal stroke, not a centerline."""
    if item.width <= 0:
        return ""
    if error is None:
        error = DEFAULT_ERROR_MM
    if not math.isfinite(error) or error <= 0:
        raise ValueError("Expected positive SVG approximation error")
    if hasattr(item, "mid"):
        points = _arc_to_polygon(item.start, item.mid, item.end, item.width, error)
    else:
        points = _oval_to_polygon(item.start, item.end, item.width, error)

    def fmt(x):
        return str(int(x)) if x == int(x) else f"{x:.6f}".rstrip("0").rstrip(".")

    d = "M " + " L ".join(f"{fmt(x)},{fmt(y)}" for x, y in points) + " Z"
    fields = {"d": d, "fill": "currentColor" if fill is None else fill}
    if stroke is not None:
        fields["stroke"] = stroke
    if stroke_width is not None:
        fields["stroke-width"] = stroke_width
    fields["fill-rule"] = "evenodd"
    for name, value in attrs.items():
        key = name.replace("_", "-")
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9.-]*", key) or key in fields:
            raise ValueError(f"Invalid or duplicate SVG attribute {key}")
        fields[key] = value
    data = " ".join(f'{key}="{escape(str(v))}"' for key, v in fields.items())
    return f"<path {data}/>"


def _stroke(ctx, width):
    return (
        f"fill:none; stroke:{escape(ctx.stroke)}; stroke-width:{ctx.fmt(width)}; "
        "stroke-linecap:round; stroke-linejoin:round;"
    )


def _filled(ctx, evenodd=False):
    extra = " fill-rule:evenodd;" if evenodd else ""
    return f"fill:{escape(ctx.fill)}; fill-opacity:1.0; stroke:none;{extra}"


def _line(ctx, start, end, width):
    x, y = start
    u, v = end
    return f'<path d="M{ctx.fmt(x)} {ctx.fmt(y)} L{ctx.fmt(u)} {ctx.fmt(v)}" style="{_stroke(ctx, width)}" />'


def _point(ctx, x, y):
    return x + ctx.offset_x, y + ctx.offset_y


def trace_svg(item, ctx, *, arc=False):
    ctx = ctx or SvgRenderContext()
    if not ctx.layer_visible(item.layer):
        return []
    start, end = (item.start_x, item.start_y), (item.end_x, item.end_y)
    width = item.width
    if arc:
        mid = item.mid_x, item.mid_y
        center, radius = _calc_arc_center(start, mid, end)
        if center is not None:
            # The trace renderer always uses a zero sweep flag.
            if (end[0] - start[0]) * (mid[1] - start[1]) <= (end[1] - start[1]) * (
                mid[0] - start[0]
            ):
                start, end = end, start
            delta = math.atan2(start[1] - center[1], start[0] - center[0]) - math.atan2(
                end[1] - center[1], end[0] - center[0]
            )
            large = int(delta % math.tau > math.pi)
            sx, sy = _point(ctx, *start)
            ex, ey = _point(ctx, *end)
            r = ctx.fmt(radius)
            return [
                f'<path d="M{ctx.fmt(sx)} {ctx.fmt(sy)} A{r} {r} 0 {large} 0 {ctx.fmt(ex)} {ctx.fmt(ey)}" style="{_stroke(ctx, width)}" />'
            ]
    return [_line(ctx, _point(ctx, *start), _point(ctx, *end), width)]


def _circle(ctx, x, y, r, style):
    return f'<circle cx="{ctx.fmt(x)}" cy="{ctx.fmt(y)}" r="{ctx.fmt(r)}" style="{style}" />'


def via_svg(item, ctx):
    ctx = ctx or SvgRenderContext()
    if ctx.layers is not None and not any(ctx.layer_visible(k) for k in item.layers):
        return []
    return [
        _circle(
            ctx,
            *_point(ctx, item.at_x, item.at_y),
            item.size / 2,
            f"fill:{escape(ctx.fill)}; stroke:none;",
        )
    ]


def zone_svg(item, ctx):
    ctx = ctx or SvgRenderContext()
    if not ctx.layer_visible(item.layer):
        return []
    result = []
    for poly in item.filled_polygons:
        if not ctx.layer_visible(poly.layer) or not poly.points:
            continue
        d = (
            "M"
            + " L".join(
                f"{ctx.fmt(x + ctx.offset_x)} {ctx.fmt(y + ctx.offset_y)}"
                for x, y in poly.points
            )
            + " Z"
        )
        result.append(f'<path d="{d}" style="fill:{escape(ctx.fill)}; stroke:none;" />')
    return result


def _polygon(ctx, points, style):
    coords = "\n".join(f"{ctx.fmt(x)},{ctx.fmt(y)}" for x, y in points)
    return f'<path d="M {coords}\nZ" style="{style}" />'


def _pad_visible(pad, ctx):
    if ctx.layers is None:
        return True
    for layer in ctx.layers:
        suffix = layer.rpartition(".")[2]
        if layer in pad.layers or (
            suffix in {"Cu", "Mask", "Paste"} and "*." + suffix in pad.layers
        ):
            return True
    return False


def _rounded(pad, ctx):
    w, h = pad.size_x / 2, pad.size_y / 2
    ratio = 0.25 if pad.roundrect_rratio is None else pad.roundrect_rratio
    r = 2 * min(w, h) * ratio
    if not 0 <= r <= min(w, h) or pad.chamfer_corners:
        raise ValueError("Unsupported chamfer or radius on SVG pad")
    if r < 0.001:
        return [(-w, h), (-w, -h), (w, -h), (w, h)]
    n = max(16, _segment_count(max(0.001, r), max(0.001, ctx.arc_error_mm)))
    step = 360.0 / n
    last = 90.0
    while last > step:
        last -= step
    first = (step + last) / 2 if abs(last) >= 0.001 else step
    angles = [0.0]
    while first < 90 - 0.001:
        angles.append(first)
        first += step
    angles.append(90.0)
    corners = [
        (-w + r, -h + r, 180),
        (w - r, -h + r, 270),
        (w - r, h - r, 0),
        (-w + r, h - r, 90),
    ]
    return [
        (x + r * math.cos(math.radians(a + t)), y + r * math.sin(math.radians(a + t)))
        for x, y, a in corners
        for t in angles
    ]


def pad_svg(pad, ctx, *, center=None):
    from .footprint import rotate_point
    from .pad import PadShape
    from .pcb_graphics import FillType

    ctx = ctx or SvgRenderContext()
    if not _pad_visible(pad, ctx):
        return []
    if pad.padstack or (pad._physical and pad._physical._overrides):
        raise ValueError("Per-layer SVG pad overrides require a fabrication layer")
    cx, cy = _point(ctx, *(center or (pad.at_x, pad.at_y)))

    def mapped(x, y, angle=pad.at_angle):
        u, v = rotate_point(x, y, -angle)
        return u + cx, v + cy

    w, h = pad.size_x / 2, pad.size_y / 2
    if pad.shape == PadShape.CIRCLE:
        return [_circle(ctx, cx, cy, w, _filled(ctx))]
    if pad.shape == PadShape.OVAL:
        angle = pad.at_angle + (90 if w > h else 0)
        d = abs(h - w)
        return [_line(ctx, mapped(0, -d, angle), mapped(0, d, angle), 2 * min(w, h))]
    if pad.shape == PadShape.CUSTOM:
        if pad.native_shape == "ELLIPSE":
            from .fab.paths import aperture

            points = aperture(cx, cy, pad.size_x, pad.size_y, pad.at_angle, "ELLIPSE")
            return [_polygon(ctx, [p[:2] for p in points], _filled(ctx, True))]
        if not pad.custom_primitives:
            raise ValueError("Missing or curved custom pad outline")
        result = []
        for p in pad.custom_primitives:
            if (
                p.primitive_type != "gr_poly"
                or not p.points
                or p.unsupported_point_kinds
            ):
                raise ValueError(f"Unsupported custom pad primitive {p.primitive_type}")
            filled = pad.native_shape == "POLYGON" or p.fill in (
                FillType.SOLID,
                FillType.YES,
            )
            style = (
                _filled(ctx, True)
                if filled
                else _stroke(ctx, p.width if p.width and p.width > 0 else 0.01)
            )
            result.append(_polygon(ctx, [mapped(x, y) for x, y in p.points], style))
        return result
    if pad.shape == PadShape.ROUNDRECT:
        if pad.native_radius is not None and pad.roundrect_rratio is None:
            raise ValueError("Unsupported native roundrect radius")
        points = _rounded(pad, ctx)
    elif pad.shape == PadShape.TRAPEZOID:
        dx, dy = (pad.rect_delta_x or 0) / 2, (pad.rect_delta_y or 0) / 2
        points = [
            (-w - dy, h + dx),
            (w + dy, h - dx),
            (w - dy, -h + dx),
            (-w + dy, -h - dx),
        ]
    elif pad.shape == PadShape.RECT:
        points = [(-w, h), (-w, -h), (w, -h), (w, h)]
    else:
        raise ValueError(f"Unsupported SVG pad shape {pad.shape}")
    return [_polygon(ctx, [mapped(x, y) for x, y in points], _filled(ctx, True))]


def _fp_graphic(item, ctx, point):
    from .pcb_graphics import FillType, GrArc, GrCircle, GrLine, GrPoly, GrRect

    if not ctx.layer_visible(item.layer):
        return []
    width = item.stroke.width if item.stroke else 0.12
    if isinstance(item, GrLine):
        return [_line(ctx, point(*item.start), point(*item.end), width)]
    if isinstance(item, GrArc):
        sx, sy = point(*item.start)
        mx, my = point(*item.mid)
        ex, ey = point(*item.end)
        center, r = _calc_arc_center((sx, sy), (mx, my), (ex, ey))
        if center is None:
            return [_line(ctx, (sx, sy), (ex, ey), width)]
        sweep = int((mx - sx) * (ey - sy) > (my - sy) * (ex - sx))
        large = int((sx - mx) * (ex - mx) + (sy - my) * (ey - my) > 0)
        d = (
            f"M{ctx.fmt(sx)} {ctx.fmt(sy)} A{ctx.fmt(r)} {ctx.fmt(r)} 0 {large} {sweep} "
            f"{ctx.fmt(ex)} {ctx.fmt(ey)}"
        )
        return [f'<path d="{d}" style="{_stroke(ctx, width)}" />']
    solid = item.fill in (FillType.SOLID, FillType.YES)
    if isinstance(item, GrCircle):
        style = (
            _filled(ctx)
            if solid
            else f"fill:none; stroke:{escape(ctx.stroke)}; stroke-width:{ctx.fmt(width)};"
        )
        return [_circle(ctx, *point(*item.center), item.radius, style)]
    if isinstance(item, GrRect):
        x1, x2 = sorted([item.start_x, item.end_x])
        y1, y2 = sorted([item.start_y, item.end_y])
        points = [point(x1, y1), point(x2, y1), point(x2, y2), point(x1, y2)]
        d = "M " + " L ".join(f"{ctx.fmt(x)},{ctx.fmt(y)}" for x, y in points) + " Z"
        style = _filled(ctx) if solid else _stroke(ctx, width)
        return [f'<path d="{d}" style="{style}" />']
    if isinstance(item, GrPoly):
        if not item.points:
            return []
        if any(item.sweeps) or item.pts_segments:
            raise ValueError("Curved footprint polygon requires native artwork")
        style = _filled(ctx, True) if solid else _stroke(ctx, width)
        return [_polygon(ctx, [point(x, y) for x, y in item.points], style)]
    raise ValueError(f"Unsupported footprint graphic {type(item).__name__}")


def footprint_svg(fp, ctx):
    """Follow the upstream graphics-only export. Labels and properties are omitted.

    Standalone upstream fragments apply the placement offset only. A saved Pro
    placement also maps the mirrored local geometry into its rotated board frame.
    """
    ctx = ctx or SvgRenderContext()
    if fp.has_native_transform and not fp.transform.is_unit_scale:
        raise ValueError("Non-unit footprint scaling requires native artwork")
    bound = fp._pcb is not None
    local = ctx.with_transform(fp.at_x, fp.at_y, fp.at_angle)
    transform = fp.transform

    def point(x, y):
        if bound:
            return _point(ctx, *transform.map_point(x, y))
        return _point(local, x, y)

    result = []
    for pad in fp.pads:
        result.extend(
            pad_svg(pad, ctx, center=pad.center) if bound else pad.to_svg(local)
        )
    for group in (fp.fp_lines, fp.fp_arcs, fp.fp_circles, fp.fp_rects, fp.fp_polys):
        for item in group:
            result.extend(_fp_graphic(item, ctx, point))
    if bound:
        for curve in fp.fp_curves:
            if not ctx.layer_visible(curve.layer):
                continue
            a, b, c, d = [
                f"{ctx.fmt(x)} {ctx.fmt(y)}"
                for x, y in (point(*p) for p in curve.points)
            ]
            result.append(
                f'<path d="M {a} C {b} {c} {d}" style="{_stroke(ctx, curve.width)}" />'
            )
    for box in fp.fp_text_boxes:
        if not box.border or not ctx.layer_visible(box.layer):
            continue
        if bound or box.polygon_points:
            raise ValueError("Unsupported native or polygonal text-box border")
        x1, x2 = sorted((box.start_x, box.end_x))
        y1, y2 = sorted((box.start_y, box.end_y))
        x, y = point(x1, y1)
        width = box.stroke.width if box.stroke else 0.12
        result.append(
            f'<rect x="{ctx.fmt(x)}" y="{ctx.fmt(y)}" width="{ctx.fmt(x2 - x1)}" height="{ctx.fmt(y2 - y1)}" style="{_stroke(ctx, width)}" />'
        )
    return result


def _route_arc_samples(start: Point, mid: Point, end: Point, width: float):
    """Sample upstream routing bounds only. Tangent caps are not copper geometry."""
    center, radius = _calc_arc_center(start, mid, end)
    if center is None or radius <= 0:
        return _oval_to_polygon(start, end, width)

    def angle(p):
        return math.atan2(p[1] - center[1], p[0] - center[0])

    def point(origin, r, a):
        return origin[0] + r * math.cos(a), origin[1] + r * math.sin(a)

    a, b = angle(start), angle(end)
    sweep = _normalize_angle(b - a)
    offset = _normalize_angle(angle(mid) - a)
    if sweep >= 0 and not 0 <= offset <= sweep:
        sweep -= math.tau
    elif sweep < 0 and not sweep <= offset <= 0:
        sweep += math.tau
    half = width / 2
    steps = max(
        8, _segment_count(radius + half, DEFAULT_ERROR_MM, abs(math.degrees(sweep)))
    )
    delta = sweep / steps
    points = [point(center, radius + half, a + i * delta) for i in range(steps + 1)]
    if radius > half:
        points.extend(
            point(center, radius - half, a + sweep - i * delta)
            for i in range(steps + 1)
        )
    else:
        points.append(center)
    count = max(4, steps // 4)
    sign = 1 if sweep >= 0 else -1
    for theta, side in ((b, 1), (a, -1)):
        cap = point(center, radius, theta)
        start_angle = theta + side * sign * math.pi / 2
        points.extend(
            point(cap, half, start_angle - sign * i * (math.pi / count))
            for i in range(1, count)
        )
    return points
