"""Compose a fabrication view without changing the underlying geometry."""

import math
import re
from html import escape
from itertools import pairwise

from .paths import bounds

COLORS = {
    "BOARD_SUBSTRATE": "#16382f",
    "BOARD_OUTLINE": "#293b42",
    "DRILLS": "#faf8f0",
    "SLOTS": "#faf8f0",
    "TOP": "#ffb969",
    "BOTTOM": "#c7a077",
    "TOP_SILK": "#fffdec",
    "BOT_SILK": "#fffdec",
    "TOP_ASSEMBLY": "#49ddd9",
    "BOT_ASSEMBLY": "#49ddd9",
    "SOLDERMASK_FILM_TOP": "#106249",
    "SOLDERMASK_FILM_BOTTOM": "#106249",
}
FILMS = {
    "SOLDERMASK_FILM_TOP": "TOP_SOLDER_MASK",
    "SOLDERMASK_FILM_BOTTOM": "BOT_SOLDER_MASK",
}


def _num(n):
    if not math.isfinite(n):
        raise ValueError("Nonfinite SVG coordinate")
    return f"{n:.6f}".rstrip("0").rstrip(".") if abs(n) >= 0.0000005 else "0"


def _path(paths, origin, closed):
    ox, oy = origin
    out = []
    for p in paths:
        out.append(f"M {_num(p[0].x - ox)} {_num(p[0].y - oy)}")
        for a, b in pairwise(p):
            if b.angle:
                r = _num(b.arc(a)[2])
                out.append(f"A {r} {r} 0 {int(abs(b.angle) > 180)} {int(b.angle < 0)}")
            else:
                out.append("L")
            out.append(f"{_num(b.x - ox)} {_num(b.y - oy)}")
        if closed:
            out.append("Z")
    return " ".join(out)


def _draw(item, origin, color, metadata):
    attrs = ""
    if metadata:
        for key, value in [
            ("source", item.source),
            ("kind", item.kind),
            ("net", item.net),
            ("pin", item.pin),
            ("label", item.label),
        ]:
            if value:
                attrs += f' data-{key}="{escape(value)}"'
        if item.plated is not None:
            attrs += f' data-plated="{str(item.plated).lower()}"'
    d = _path(item.paths, origin, item.fill)
    return f'<path{attrs} d="{d}" fill="{color if item.fill else "none"}" stroke="{color if item.width else "none"}" stroke-width="{_num(item.width)}"/>'


def write_svg_board(
    view,
    layers,
    *,
    mirror=False,
    scale=1,
    size_unit="mm",
    margin_mm=0,
    clip_to_outline=True,
    clip_holes_from_copper=True,
    styles=None,
    include_metadata=True,
    frame_mm=None,
    projections=None,
    isolated=False,
):
    """Return one self-contained SVG. Frame coordinates use document mm."""
    if not layers or len(set(layers)) != len(layers):
        raise ValueError("Select distinct layers")
    if not (
        scale > 0 and margin_mm >= 0 and size_unit in ("", "px", "mm", "in", "mil")
    ):
        raise ValueError("Invalid SVG scale, margin or size unit")
    contours = [p for item in view.layers["BOARD_OUTLINE"] for p in item.paths]
    x, y, u, v = frame_mm if frame_mm is not None else bounds(contours)
    ox, oy = view.origin
    w, h = u - x + 2 * margin_mm, v - y + 2 * margin_mm
    if w <= 0 or h <= 0 or u <= x or v <= y:
        raise ValueError("Invalid SVG frame")
    box = " ".join(map(_num, (x - ox - margin_mm, y - oy - margin_mm, w, h)))
    profile = _path(contours, view.origin, True)
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}" width="{_num(w * scale)}{size_unit}" height="{_num(h * scale)}{size_unit}" data-layer="Board" data-unit-nm="1000000" data-origin-nm="{_num(ox * 1e6)} {_num(-oy * 1e6)}" fill-rule="evenodd" stroke-linejoin="round" stroke-linecap="round">'
    ]
    if mirror:
        out.append(f'<g transform="matrix(-1 0 0 1 {_num(x + u - 2 * ox)} 0)">')
    out.append(
        f'<defs><clipPath id="profile"><path d="{profile}" clip-rule="evenodd"/></clipPath>'
    )

    def mask(name, items):
        out.append(
            f'<mask id="{name}" maskUnits="userSpaceOnUse" x="{_num(x - ox - margin_mm)}" y="{_num(y - oy - margin_mm)}" width="{_num(w)}" height="{_num(h)}"><rect x="{_num(x - ox - margin_mm)}" y="{_num(y - oy - margin_mm)}" width="{_num(w)}" height="{_num(h)}" fill="white"/>'
        )
        out.extend(_draw(item, view.origin, "black", False) for item in items)
        out.append("</mask>")

    if clip_holes_from_copper:
        mask("holes", view.layers["DRILLS"] + view.layers["SLOTS"])
    for layer in layers:
        if layer in FILMS:
            mask(layer, view.layers[FILMS[layer]])
    if projections and not isolated:
        attrs = f'x="{_num(x - ox - margin_mm)}" y="{_num(y - oy - margin_mm)}" width="{_num(w)}" height="{_num(h)}"'
        out.append(
            f'<mask id="open-space" maskUnits="userSpaceOnUse" {attrs}><rect {attrs} fill="white"/><path d="{profile}" fill="black" fill-rule="evenodd"/>'
        )
        out.extend(
            _draw(i, view.origin, "white", False)
            for i in view.layers["DRILLS"] + view.layers["SLOTS"]
            if i.kind != "via"
        )
        out.append("</mask>")
    out.append("</defs>")
    for key in layers:
        style = (styles or {}).get(key, {})
        color = style.get("color", COLORS.get(key, "#cf763f"))
        opacity = style.get("opacity", 0.75 if key in FILMS else 1)
        if (
            not re.fullmatch(r"#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?", color)
            or not 0 <= opacity <= 1
        ):
            raise ValueError(f"Invalid style for {key}")
        attrs = ""
        if (
            clip_to_outline
            and key not in (projections or {})
            and key not in ("BOARD_OUTLINE", "BOARD_CUTOUTS")
        ):
            attrs += ' clip-path="url(#profile)"'
        if key in FILMS:
            attrs += f' mask="url(#{key})"'
        elif clip_holes_from_copper and (
            key in ("TOP", "BOTTOM") or key.startswith("INNER_")
        ):
            attrs += ' mask="url(#holes)"'
        polarity = "negative" if key in FILMS else "positive"
        out.append(
            f'<g data-key="{escape(key)}" data-polarity="{polarity}" opacity="{_num(opacity)}"{attrs}>'
        )
        if key == "BOARD_SUBSTRATE" or key in FILMS:
            out.append(f'<path d="{profile}" fill="{color}"/>')
        elif key in (projections or {}):
            from .illustration import overlay

            faces, style = projections[key]
            out.extend(overlay(view, faces, key, style, include_metadata, isolated))
        elif key in view.layers:
            out.extend(
                _draw(item, view.origin, color, include_metadata)
                for item in view.layers[key]
            )
        else:
            raise ValueError(f"Missing layer {key}")
        out.append("</g>")
    if mirror:
        out.append("</g>")
    out.append("</svg>")
    return "\n".join(out) + "\n"
