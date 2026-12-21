# Adapted from KiCad Monkey kicad_sym_pin and kicad_lib_symbol at
# c85d679c8de4bbba2abe9d966185f7d45cc93556.
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""Library fragments in symbol-local millimetres."""

from __future__ import annotations

import math
from html import escape

from .graphic_svg import SvgRenderContext
from .pcb_graphics import BoundingBox
from .symbol_graphics import _text


def pin_svg(pin, ctx):
    if pin.hide:
        return []
    ctx = ctx or SvgRenderContext()
    x, y = pin.end_point
    stroke = escape(ctx.stroke)
    result = [
        f'<line x1="{ctx.fmt(pin.at_x)}" y1="{ctx.fmt(pin.at_y)}" x2="{ctx.fmt(x)}" y2="{ctx.fmt(y)}" stroke="{stroke}" stroke-width="0.15"/>'
    ]
    style = getattr(pin.graphic_style, "value", pin.graphic_style)
    if style == "inverted":
        result.append(
            f'<circle cx="{ctx.fmt(x)}" cy="{ctx.fmt(y)}" r="{ctx.fmt(0.3)}" fill="none" stroke="{stroke}" stroke-width="0.1"/>'
        )
    if pin.source is not None:
        for label in pin._labels:
            result.extend(label.to_svg(ctx))
        return result
    rad = math.radians(pin.at_angle)
    dx, dy = 0.5 * math.cos(rad), 0.5 * math.sin(rad)
    if pin.number:
        font = getattr(pin.number_effects, "font", None)
        result.append(
            _text(
                ctx,
                pin.number,
                pin.at_x + dy,
                pin.at_y + dx,
                font.size_y if font else 0.8,
            )
        )
    if pin.name and pin.name != "~":
        font = getattr(pin.name_effects, "font", None)
        result.append(
            _text(ctx, pin.name, x + dx, y - dy, font.size_y if font else 0.8, "start")
        )
    return result


def standalone_svg(symbol, options, theme):
    """Wrap standalone geometry without the project-only Pro drawing adapter."""
    if theme is not None or (symbol.extends and not symbol.subsymbols):
        raise ValueError(
            "Standalone symbol SVG does not support themes or inherited bodies"
        )
    if type(options.unit) is not int or not 1 <= options.unit <= symbol.unit_count:
        raise ValueError("Unknown symbol unit")
    if not math.isfinite(options.margin_ratio) or options.margin_ratio < 0:
        raise ValueError("Invalid margin_ratio")
    box = BoundingBox()
    for part in symbol.subsymbols:
        if part.unit in (0, options.unit) and part.style == options.style:
            box.merge(part.get_bounds())
            for pin in part.pins:
                if not pin.hide:
                    # Reserve room for browser text in the fragment preview.
                    for text, effects, point in (
                        (pin.name, pin.name_effects, pin.end_point),
                        (pin.number, pin.number_effects, (pin.at_x, pin.at_y)),
                    ):
                        if text:
                            font = getattr(effects, "font", None)
                            height = font.size_y if font else 0.8
                            box.merge(
                                BoundingBox.from_points([point]).expand_by_xy(
                                    0.5 + len(text) * height, 0.5 + height
                                )
                            )
    fields = []
    if options.include_properties:
        ctx = SvgRenderContext()
        for prop in symbol.properties:
            if prop.hide or getattr(prop.effects, "hide", False):
                continue
            text = f"{prop.key} = {prop.value}" if prop.show_name else prop.value
            size = (
                prop.effects.font.size_y
                if prop.effects and prop.effects.font
                else prop.font_size
            )
            box.merge(
                BoundingBox.from_points([(prop.at_x, prop.at_y)]).expand_by(
                    max(1, len(text)) * size
                )
            )
            fields.append(
                _text(ctx, text, prop.at_x, prop.at_y, size, angle=prop.at_angle)
            )
    if not box.is_valid():
        raise ValueError("No drawable geometry for this unit and style")
    box = box.expand_by(max(0.1, max(box.width, box.height) * options.margin_ratio))
    body = "".join(symbol.to_svg(unit=options.unit, style=options.style))
    body += "".join(fields)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box.min_x} {box.min_y} {box.width} {box.height}">'
        f"<title>{escape(symbol.name)}</title>{body}</svg>"
    )
