"""Standalone sheet preview in millimetres. Saved pages use drawing.draw_page."""

from __future__ import annotations

import math
import re
from html import escape
from pathlib import Path

from .easyeda_library import LibSymbol
from .easyeda_schematic import (
    SchBus,
    SchBusEntry,
    SchGlobalLabel,
    SchHierarchicalLabel,
    SchJunction,
    SchLabel,
    SchNoConnect,
    SchSheet,
    SchSymbol,
    SchWire,
)
from .graphic_svg import SvgRenderContext
from .pcb_graphics import BoundingBox, GrArc, GrCircle, GrPoly, GrRect
from .schematic_types import SchText, SchTextBox
from .symbol_graphics import _PlacedContext, _text


def page_svg(
    page,
    *,
    source_path,
    document_id,
    sheet_index,
    sheet_count,
    sheet_path,
    sheet_instance_path,
    sheet_name,
    project_vars,
):
    """Render placed bodies, fields, hierarchy, wires and labels in page coordinates."""
    path = source_path or page.source_path
    stem = Path(path).stem if path else ""
    uid = document_id or page.uuid or stem
    variables = {**(project_vars or {}), "#": sheet_index, "##": sheet_count}
    ctx = SvgRenderContext()
    fmt = ctx.fmt
    box = BoundingBox()
    out = []

    def text(value, x, y, angle=0, effects=None):
        if not value or getattr(effects, "hide", False):
            return
        value = re.sub(
            r"\$\{([^{}]+)\}", lambda m: str(variables.get(m[1], m[0])), str(value)
        )
        size = getattr(getattr(effects, "font", None), "size_y", None) or 1.27
        box.merge(
            BoundingBox.from_points([(x, y)]).expand_by(size * max(1, len(value)) / 2)
        )
        out.append(_text(ctx, value, x, y, size, angle=angle))

    def line(points, stroke=None):
        if len(points) < 2:
            return
        box.merge(BoundingBox.from_points(points))
        width = getattr(stroke, "width", 0) or 0.15
        coords = " ".join(f"{fmt(x)},{fmt(y)}" for x, y in points)
        out.append(
            f'<polyline points="{coords}" stroke="black" stroke-width="{fmt(width)}" fill="none"/>'
        )

    def symbol(item):
        lib = page.get_lib_symbol_for_symbol(item)
        if lib is None:
            raise ValueError(f"Unresolved library symbol {item.lib_id}")
        if lib.extends:
            raise ValueError(f"Unresolved inherited symbol {lib.name}")
        if item.mirror not in (None, "", "x", "y"):
            raise ValueError(f"Unsupported mirror {item.mirror}")
        sx = -1 if item.mirror == "y" else 1
        sy = 1 if item.mirror == "x" else -1
        angle = math.radians(-item.at_angle)
        style = max(0, item.convert - 1)
        for part in lib.subsymbols:
            if part.unit not in (0, item.unit) or part.style != style:
                continue
            bounds = part.get_bounds()
            if bounds.is_valid():
                for x in (bounds.min_x, bounds.max_x):
                    for y in (bounds.min_y, bounds.max_y):
                        box.expand(
                            (
                                item.at_x
                                + sx * x * math.cos(angle)
                                - sy * y * math.sin(angle),
                                item.at_y
                                + sx * x * math.sin(angle)
                                + sy * y * math.cos(angle),
                            )
                        )
        placement = _PlacedContext(text_scale=(sx, sy))
        body = "".join(lib.to_svg(placement, unit=item.unit, style=style))
        if not body:
            raise ValueError(
                f"No drawable body for {lib.name} unit {item.unit} style {style}"
            )
        transform = f"translate({fmt(item.at_x)} {fmt(item.at_y)}) rotate({fmt(-item.at_angle)}) scale({sx} {sy})"
        out.append(f'<g transform="{transform}">{body}</g>')

    for item in page.iter_objects():
        if isinstance(item, LibSymbol):
            continue
        if isinstance(item, (SchWire, SchBus)):
            if any(
                getattr(end, "is_active", False)
                for end in (item.start_shape, item.end_shape)
            ):
                raise ValueError("Unsupported wire end shape")
            line(item.points, item.stroke)
            continue
        if isinstance(item, (GrArc, GrCircle, GrRect, GrPoly)):
            box.merge(item.get_bounds())
            width = fmt(item.stroke.width or 0.15)
            if isinstance(item, GrArc):
                from .drawing import _arc

                arc = _arc(item.start, item.mid, item.end)
                out.append(
                    f'<path d="M {fmt(item.start_x)} {fmt(item.start_y)} {arc}" fill="none" stroke="black" stroke-width="{width}"/>'
                )
            elif isinstance(item, GrCircle):
                out.append(
                    f'<circle cx="{fmt(item.center_x)}" cy="{fmt(item.center_y)}" r="{fmt(item.radius)}" fill="none" stroke="black" stroke-width="{width}"/>'
                )
            elif isinstance(item, GrRect):
                line(
                    [
                        item.start,
                        (item.end_x, item.start_y),
                        item.end,
                        (item.start_x, item.end_y),
                        item.start,
                    ],
                    item.stroke,
                )
            elif item.sweeps or item.pts_segments:
                raise ValueError("Unsupported curved polyline")
            else:
                line(item.points, item.stroke)
            continue
        if not hasattr(item, "at_x") or not hasattr(item, "at_y"):
            raise TypeError(f"Unsupported standalone graphic {type(item).__name__}")
        x, y = item.at_x, item.at_y
        if isinstance(item, SchBusEntry):
            line([(x, y), (x + item.size_x, y + item.size_y)], item.stroke)
        elif isinstance(item, SchNoConnect):
            for dy in (-0.5, 0.5):
                line([(x - 0.5, y - dy), (x + 0.5, y + dy)])
        elif isinstance(item, SchJunction):
            radius = (item.diameter or 0.9) / 2
            box.merge(BoundingBox.from_points([(x, y)]).expand_by(radius))
            out.append(f'<circle cx="{fmt(x)}" cy="{fmt(y)}" r="{fmt(radius)}"/>')
        elif isinstance(
            item, (SchLabel, SchHierarchicalLabel, SchGlobalLabel, SchText)
        ):
            text(item.text, x, y, item.at_angle, item.effects)
        elif isinstance(item, (SchTextBox, SchSheet)):
            w, h = item.size_x, item.size_y
            line([(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)], item.stroke)
            if isinstance(item, SchTextBox):
                text(item.text, x + w / 2, y + h / 2, item.at_angle, item.effects)
            else:
                for pin in item.pins:
                    text(pin.name, pin.at_x, pin.at_y, pin.at_angle, pin.effects)
        elif isinstance(item, SchSymbol):
            symbol(item)
        else:
            raise TypeError(f"Unsupported standalone graphic {type(item).__name__}")
        for prop in getattr(item, "properties", ()):
            if not prop.hide:
                text(prop.value, prop.at_x, prop.at_y, prop.at_angle, prop.effects)
    if not box.is_valid():
        box = BoundingBox(0, 0, 297, 210)
    box = box.expand_by(5)
    view = " ".join(fmt(n) for n in (box.min_x, box.min_y, box.width, box.height))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}" '
        f'data-document="{escape(uid)}" data-sheet="{escape(sheet_instance_path or sheet_path)}">'
        f"<title>{escape(sheet_name or stem)}</title>{''.join(out)}</svg>"
    )
