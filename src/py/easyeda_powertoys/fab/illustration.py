"""Orthographic projections of revision-bound, closed assembly meshes.

Points are canvas-relative in mm. Z is measured towards the viewer from the
viewed surface. Behind-surface polygons are masked by the SVG board profile.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, replace

from .paths import MIL, Pose, bounds
from .text import strokes

THEMES = {
    "saved": "auto",
    "white": "#EEEEEE",
    "black": "#000000",
    "blue": "#1D4F91",
    "red": "#A62A2A",
    "purple": "#6F3C8A",
    "yellow": "#D6A600",
    "green": "#176B3A",
}
PROJECTIONS = {
    f"{prefix}_{side}{suffix}": (side, mode)
    for side in ("TOP", "BOTTOM")
    for prefix, suffix, mode in (
        ("ILLUSTRATION", "", "shaded"),
        ("ASSEMBLY_HLR", "", "detail"),
        ("ASSEMBLY_HLR", "_DETAIL", "detail"),
        ("ASSEMBLY_HLR", "_OUTLINE", "outline"),
        ("ASSEMBLY_BOUNDS", "_MODEL", "model"),
        ("ASSEMBLY_BOUNDS", "_PADS", "pads"),
    )
}


def palette(mask, theme=None, saved="green"):
    """Resolve a saved mask or an explicit color and contrasting silkscreen."""
    if theme:
        mask = THEMES[theme]
    if mask == "auto":
        if saved is None:
            return "auto", "contrast"
        mask = THEMES.get(saved, saved)
    if not re.fullmatch(r"#[a-fA-F0-9]{6}", mask):
        raise ValueError("Expected auto or #RRGGBB for solder mask")
    light = sum(
        int(mask[i : i + 2], 16) * w
        for i, w in zip((1, 3, 5), (0.2126, 0.7152, 0.0722))
    )
    black = theme == "white" if theme and theme != "saved" else light >= 160
    return mask, "#000000" if black else "#F5F5F5"


def fit_labels(view, side, font="Newstroke"):
    """Fit vector designators to each assembly envelope in document coordinates."""
    frames = {
        i.source: bounds(i.paths) for i in view.layers["ASSEMBLY_OUTLINES_" + side]
    }
    key = "ASSEMBLY_DESIGNATORS_" + side
    labels = []
    for i in view.layers[key]:
        if i.source not in frames:
            labels.append(i)
            continue
        x, y, u, v = frames[i.source]

        def draw(size, ref=i.label, cx=(x + u) / 2, cy=(y + v) / 2):
            return strokes(
                ref,
                "CENTER_MIDDLE",
                size / MIL,
                mirror=side == "BOTTOM",
                family=font,
                pose=Pose(cx, cy),
            )

        a, b, c, d = bounds(draw(1))
        size = min(2.5, 0.78 * (u - x) / (c - a), 0.72 * (v - y) / (d - b))
        labels.append(replace(i, paths=draw(size), width=size * 0.135))
    view.layers[key] = labels


def isolate(view, ref):
    """Keep only artwork owned by the selected placement and return its bounds."""
    for k, items in view.layers.items():
        if k != "BOARD_OUTLINE":
            view.layers[k] = [i for i in items if i.source.split("/", 1)[0] == ref]
    return bounds(
        [
            p
            for k, items in view.layers.items()
            if k != "BOARD_OUTLINE"
            for i in items
            for p in i.paths
        ]
    )


@dataclass(frozen=True)
class Style:
    line_mode: str = "arcs"
    arc_tolerance_mm: float = 0.005
    outline_width_mm: float = 0.025
    detail_width_mm: float = 0.01375

    def __post_init__(self):
        if (
            self.line_mode not in ("arcs", "lines", "curves")
            or not all(
                type(x) in (float, int) and math.isfinite(x) and 0 <= x <= 10
                for x in (
                    self.arc_tolerance_mm,
                    self.outline_width_mm,
                    self.detail_width_mm,
                )
            )
            or not 1e-6 <= self.arc_tolerance_mm <= 1
        ):
            raise ValueError("Invalid projection style")


def _clip(points, back):
    """Split faces at the board surface, preserving the interpolated cut edge."""
    out = []
    a = points[-1]
    for b in points:
        if (a[2] < 0) != (b[2] < 0):
            t = a[2] / (a[2] - b[2])
            out.append(tuple(a[j] + (b[j] - a[j]) * t for j in range(2)))
        if (b[2] < 0) == back:
            out.append(b[:2])
        a = b
    return out


def _rings(polygons):
    from shapely import union_all

    from .solid import polygons as split

    return [
        [[round(x, 6), round(y, 6)] for x, y in ring.coords]
        for poly in split(union_all(polygons, grid_size=1e-6))
        for ring in [poly.exterior, *poly.interiors]
    ]


def _surface(shell, side, h, color):
    from shapely import Polygon

    direction = 1 if side == "TOP" else -1
    z0 = h if direction == 1 else 0
    polygons = defaultdict(list)
    for (face,) in shell:
        a, b, c = face
        x, y, z = (n - m for n, m in zip(b, a))
        u, v, w = (n - m for n, m in zip(c, a))
        nx, ny, nz = y * w - z * v, z * u - x * w, (x * v - y * u) * direction
        if nz <= 1e-12:
            continue
        # A directional light above the viewer's upper left, quantized in toon bands.
        light = (-0.45 * direction * nx + 0.55 * ny + 0.7 * nz) / math.hypot(nx, ny, nz)
        tone = min(10, max(0, int(light * 10)))
        shade = "#" + "".join(
            f"{min(255, round(int(color[j : j + 2], 16) * (0.53 + 0.08 * tone) + tone * 3)):02x}"
            for j in (1, 3, 5)
        )
        points = [(x, -y, (z - z0) * direction) for x, y, z in face]
        for back in {p[2] < 0 for p in points}:
            ring = _clip(points, back)
            if len(ring) >= 3:
                polygons[back, shade].append(
                    (sum(p[2] for p in points) / 3, Polygon(ring))
                )
    for back in (True, False):
        buckets = []
        union = []
        for (hidden, shade), pieces in polygons.items():
            if hidden != back:
                continue
            parts = [p for _, p in pieces]
            union.extend(parts)
            buckets.append(
                (sum(z for z, _ in pieces) / len(pieces), shade, _rings(parts))
            )
        if union:
            yield (
                back,
                max(d for d, _, _ in buckets),
                [["", _rings(union)]]
                + [[shade, paths] for _, shade, paths in sorted(buckets)],
            )


def project_faces(groups, side, height):
    """Return ordered vector bands. No user-provided SVG is imported."""
    pieces = []
    for ref, color, _, shells in groups:
        for shell in shells:
            for back, depth, bands in _surface(shell, side, height, color):
                pieces.append((not back, depth, ref, bands))
    return [
        [name, not front, shade, rings]
        for front, _, name, bands in sorted(pieces, key=lambda p: p[:3])
        for shade, rings in bands
        if rings
    ]


def validate_faces(rows, refs):
    if (
        not isinstance(rows, list)
        or {row[0] for row in rows} != refs
        or any(
            ref not in refs
            or type(back) != bool
            or (shade != "" and not re.fullmatch("#[0-9a-fA-F]{6}", shade))
            or not isinstance(rings, list)
            or not rings
            or any(
                len(r) < 4
                or r[0] != r[-1]
                or any(
                    len(p) != 2
                    or any(
                        type(n) not in (float, int) or not -1e6 <= n <= 1e6 for n in p
                    )
                    for p in r
                )
                for r in rings
            )
            for ref, back, shade, rings in rows
        )
    ):
        raise ValueError("Invalid projection cache")
    return rows


def scene(
    project,
    board=None,
    *,
    plan=None,
    models=None,
    embedded_only=False,
    require_models=False,
    footprint=None,
):
    """Return a virtual view, model provenance, placed meshes, and board height."""
    from ..assembly import apply_variant, read_assembly
    from ..stackup import Stackup
    from .solid import Options
    from .solid.models import components
    from .virtual import virtual_view

    if not project.board(board).pcb.of("COMPONENT") and plan is None and not footprint:
        from . import FabView
        from .virtual import KEYS

        view = FabView.from_project(project, board)
        view.layers.update({key: [] for key in KEYS})
        return view, [], [], 0
    view = virtual_view(project, board, plan=plan)
    parts = read_assembly(project, board)
    if plan is not None:
        parts = apply_variant(parts, plan)
    if footprint:
        parts = [p for p in parts if p.ref == footprint]
        if len(parts) != 1:
            raise ValueError("Select exactly one footprint")
    if models and not embedded_only:
        import json

        doc = project.board(board).pcb
        stack = Stackup.read([(a.header, a.body) for a in doc.atoms])
        phys = {
            json.loads(a.key[2])[1]: a.body["thickness"] * MIL
            for a in doc.of("LAYER_PHYS")
        }
        masks = [phys[5], phys[6]]
        if not all(math.isfinite(x) and x >= 0 for x in masks):
            raise ValueError("Invalid mask thickness")
        h = sum(stack.copper_mm) + sum(stack.dielectric_mm) + sum(masks)
    else:
        h = 0
    rows, groups = components(
        parts,
        h,
        None if embedded_only else models,
        Options(embedded_only=embedded_only, require_models=require_models),
    )
    return view, rows, groups, h


def _curve(r, i, tolerance):
    """Recognize a run of small circular chords, fitting both vertices and midpoints."""
    if i + 4 >= len(r):
        return None
    x, y = r[i]
    a, b = r[i + 2][0] - x, r[i + 2][1] - y
    c, d = r[i + 4][0] - x, r[i + 4][1] - y
    det = 2 * (a * d - b * c)
    if abs(det) < 1e-12:
        return None
    cx = x + ((a * a + b * b) * d - (c * c + d * d) * b) / det
    cy = y + ((c * c + d * d) * a - (a * a + b * b) * c) / det
    radius = math.hypot(cx - x, cy - y)
    sweep = 0
    j = i
    while j + 1 < len(r):
        x1, y1 = r[j + 1]
        step = math.atan2(
            (x - cx) * (y1 - cy) - (y - cy) * (x1 - cx),
            (x - cx) * (x1 - cx) + (y - cy) * (y1 - cy),
        )
        if (
            step * det <= 0
            or abs(step) > 0.55
            or abs(sweep + step) > math.pi / 2
            or abs(math.hypot(x1 - cx, y1 - cy) - radius) > tolerance
            or abs(math.hypot((x + x1) / 2 - cx, (y + y1) / 2 - cy) - radius)
            > tolerance
        ):
            break
        sweep += step
        j += 1
        x, y = x1, y1
    if j >= i + 4 and abs(sweep) > 1e-4:
        return j, cx, cy, radius, sweep


def contour(rings, style):
    from .svg import _num

    cmd = []
    for ring in rings:
        cmd.append(f"M {_num(ring[0][0])} {_num(ring[0][1])}")
        i = 0
        while i < len(ring) - 1:
            fit = (
                _curve(ring, i, style.arc_tolerance_mm)
                if style.line_mode != "lines"
                else None
            )
            if not fit:
                cmd.append("L")
                i += 1
            else:
                j, cx, cy, r, theta = fit
                if (
                    style.line_mode == "curves"
                    and r * abs(theta) ** 6 * 2e-5 <= style.arc_tolerance_mm
                ):
                    k = 4 / 3 * math.tan(theta / 4)
                    x, y = ring[i]
                    u, v = ring[j]
                    cmd.extend(
                        [
                            "C",
                            *map(
                                _num,
                                (
                                    x - k * (y - cy),
                                    y + k * (x - cx),
                                    u + k * (v - cy),
                                    v - k * (u - cx),
                                ),
                            ),
                        ]
                    )
                else:
                    cmd.append(f"A {_num(r)} {_num(r)} 0 0 {int(theta > 0)}")
                i = j
            cmd.extend(map(_num, ring[i]))
        cmd.append("Z")
    return " ".join(cmd)


def overlay(view, faces, layer, style, metadata, isolated):
    from html import escape

    from .svg import _draw, _num

    side, mode = PROJECTIONS[layer]
    placed = set()
    for ref, back, shade, rings in faces:
        placed.add(ref)
        if mode == "pads" or (mode != "shaded" and shade):
            continue
        if mode == "model":
            points = [pt for r in rings for pt in r]
            xs, ys = zip(*points)
            x, y, u, v = min(xs), min(ys), max(xs), max(ys)
            rings = [[[x, y], [u, y], [u, v], [x, v], [x, y]]]
        attrs = (
            f' data-source="{escape(ref)}" data-kind="projection"' if metadata else ""
        )
        if back and not isolated:
            attrs += ' mask="url(#open-space)"'
        stroke = "#18212c" if not shade else shade
        width = style.outline_width_mm if not shade else style.detail_width_mm
        fill = shade or (
            "#ffffff" if mode == "detail" else "#232e3c" if mode == "shaded" else "none"
        )
        yield f'<path{attrs} d="{contour(rings, style)}" fill="{fill}" stroke="{stroke}" stroke-width="{_num(width)}"/>'
    for item in view.layers["ASSEMBLY_OUTLINES_" + side]:
        if item.source not in placed or mode == "pads":
            yield _draw(
                replace(item, kind="fallback", width=0.055),
                view.origin,
                "#c3cfdd",
                metadata,
            )
