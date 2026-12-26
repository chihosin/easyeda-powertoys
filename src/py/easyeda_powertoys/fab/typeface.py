"""Local Pro FONT records for unshaped, monospaced TrueType labels."""

from __future__ import annotations

import math
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

from ..eprj3 import compact


def text_cache(font_path: str | Path, text: str, size_mil: float) -> tuple[str, dict]:
    """Build one native FONT ID and payload without installing or embedding a font.

    The name in slot 2 identifies the actual face. The size in slot 3 and
    local Y-up paths are in 10 mil units, width and height in mil. Keep
    alignment, rotation, mirroring and placement on the STRING record.
    """
    if isinstance(size_mil, bool) or not math.isfinite(size_mil) or size_mil <= 0:
        raise ValueError("Expected a finite positive font size in mil")
    if not text.strip() or not text.isprintable():
        raise ValueError("Expected a printable single line of text")
    try:
        from fontTools.pens.basePen import BasePen
        from fontTools.ttLib import TTFont
    except ImportError as error:
        raise ImportError("Building a local FONT record requires fonttools") from error

    with TTFont(font_path) as font:
        if "glyf" not in font or "fvar" in font or not font["post"].isFixedPitch:
            raise ValueError("Expected a static monospaced TrueType font")
        name = font["name"].getBestFullName()
        if not name:
            raise ValueError("Missing full font name")
        size = float(Decimal(str(size_mil)) / 10)
        key = compact(
            [text, name, int(size) if size.is_integer() else size, 10, 0, 0, 0, 0]
        )
        em = font["head"].unitsPerEm
        metrics = font["hhea"]
        # Center the font's line metrics in an em box. Do not fit each glyph.
        baseline = (em - metrics.ascent - metrics.descent) / 2
        scale = size / em
        cmap = font.getBestCmap()
        glyphs = font.getGlyphSet()

        class Pen(BasePen):
            def _moveTo(self, pt):
                self.points = []
                self._lineTo(pt)

            def _lineTo(self, pt):
                x, y = pt
                point = round((offset + x) * scale, 5), round((baseline + y) * scale, 5)
                if not self.points or self.points[-1] != point:
                    self.points.append(point)

            def _qCurveToOne(self, control, end):
                x, y = self._getCurrentPoint()
                dx, dy = control[0] - x, control[1] - y
                ax, ay = end[0] - x - 2 * dx, end[1] - y - 2 * dy
                # Quadratic chord error <= |P0 - 2P1 + P2|/(4*n*n).
                # Budget 0.0005 mm plus at most 0.000002 mm for rounding.
                deviation = math.hypot(ax, ay) * scale * 0.254 / 4
                n = max(1, math.ceil(math.sqrt(deviation / 0.0005)))
                for i in range(1, n):
                    t = i / n
                    self._lineTo((x + t * (2 * dx + t * ax), y + t * (2 * dy + t * ay)))
                self._lineTo(end)

            def _closePath(self):
                points = self.points
                if points[0] != points[-1]:
                    points.append(points[0])
                # TrueType exteriors run clockwise. Pro stores positive exteriors.
                points.reverse()
                area = sum(x * v - y * u for (x, y), (u, v) in pairwise(points))
                if not area:
                    raise ValueError(f"Degenerate contour for {char!r}")
                rings.append(
                    (abs(area), [*points[0], "L", *(v for p in points[1:] for v in p)])
                )

        pen = Pen(glyphs)
        offset = 0
        paths = []
        for char in text:
            glyph_name = cmap.get(ord(char))
            if not glyph_name:
                raise ValueError(f"Missing glyph U+{ord(char):04X} in {name}")
            rings = []
            glyph = glyphs[glyph_name]
            glyph.draw(pen)
            # A containing ring must precede its holes and any nested islands.
            paths.extend(ring for _, ring in sorted(rings, key=lambda r: -r[0]))
            offset += glyph.width
        if not paths:
            raise ValueError("No drawable text")
        return key, {"width": offset * size_mil / em, "height": size_mil, "path": paths}


def silk_face(font_path):
    """Read the native family and weight from one supported upright TTF face."""
    from fontTools.ttLib import TTFont, TTLibError

    try:
        with TTFont(font_path) as font:
            name = font["name"]
            family, style = name.getBestFamilyName(), name.getBestSubFamilyName()
            full = name.getBestFullName()
            if not family or not full or style not in ("Bold", "Regular"):
                raise ValueError("Expected an upright Regular or Bold silk face")
            return family, style == "Bold", full
    except TTLibError as exc:
        raise ValueError("Invalid silk font") from exc


def silk_paths(font_path, row, pose):
    """Readable target at the *physical* face, independent of the stored mirror bit.

    Use the saved board STRING anchor and a static monospaced face.
    Coordinates stay in top-view board space, so the bottom target is reflected
    after rotation around its anchor. Never substitute this target for the native film.
    """
    if row["layerId"] not in (3, 4) or row.get("italic") or row.get("reverse"):
        raise ValueError("Expected upright positive silkscreen")
    try:
        horizontal, vertical = row["origin"].split("_")
        ax = {"LEFT": 0, "CENTER": 0.5, "RIGHT": 1}[horizontal]
        ay = {"BOTTOM": 0, "MIDDLE": 0.5, "TOP": 1}[vertical]
    except (AttributeError, KeyError, ValueError) as error:
        raise ValueError(f"Invalid silk origin {row.get('origin')!r}") from error
    family, bold, full = silk_face(font_path)
    if not (
        (row["fontFamily"] == family and bool(row.get("bold")) == bold)
        or (row["fontFamily"] == full and not row.get("bold"))
    ):
        raise ValueError(
            "Requested font family or weight does not match the supplied face"
        )
    _, cache = text_cache(font_path, row["text"], row["fontSize"])
    # Reflecting the rotated glyph reverses the angle in local coordinates.
    if row["layerId"] == 4:
        from .paths import Pose

        pose = Pose(pose.x, pose.y, -pose.angle)
    direction = 1 if row["layerId"] == 3 else -1
    paths = []
    for ring in cache["path"]:
        coords = ring[:2] + ring[3:]
        paths.append(
            tuple(
                pose.point(
                    direction * (x * 10 - cache["width"] * ax),
                    y * 10 - cache["height"] * ay,
                )
                for x, y in zip(coords[::2], coords[1::2], strict=True)
            )
        )
    return tuple(paths)


def silk_match(paths, ink):
    """Absolute, unscaled intersection-over-union in a label's board-space window."""
    from shapely import Polygon

    expected = Polygon()
    for path in paths:
        expected = expected.symmetric_difference(Polygon([v[:2] for v in path]))
    if not expected.area or not expected.is_valid:
        raise ValueError("Invalid silk contour")
    actual = ink.intersection(expected.envelope.buffer(0.02))
    return {
        "iou": expected.intersection(actual).area / expected.union(actual).area,
        "bounds": expected.bounds,
        "expected_mm2": expected.area,
        "observed_mm2": actual.area,
    }
