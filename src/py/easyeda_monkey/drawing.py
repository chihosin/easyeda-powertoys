"""Read-only document plots. Schematics use 0.01 inch SVG units, positive Y down."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from html import escape
from pathlib import Path

from .drawing_assets import embedded_art
from .easyeda_library import EasyEDAFootprint, EasyEDALibSymbol
from .easyeda_schematic import EasyEDASchematic, EasyEDASchematicInstance, SchSymbol
from .eprj3 import Document
from .fab import LAYERS, FabView
from .fab.paths import bounds
from .fab.svg import _num, write_svg_board
from .schematic import TITLE_FIELDS, Page, _resolve_text
from .schematic_graph import _number, _xy


@dataclass
class Drawing:
    svg: str
    layout: dict


@dataclass(frozen=True)
class _Pose:
    x: float = 0
    y: float = 0
    rotation: float = 0
    mirror: bool = False

    def point(self, x, y):
        if self.mirror:
            x = -x
        a = math.radians(self.rotation)
        return (
            self.x + x * math.cos(a) - y * math.sin(a),
            -self.y - x * math.sin(a) - y * math.cos(a),
        )


def _pair(point):
    return " ".join(map(_num, point))


def _box(points, margin=0):
    xs, ys = zip(*points)
    return [
        min(xs) - margin,
        min(ys) - margin,
        max(xs) - min(xs) + 2 * margin,
        max(ys) - min(ys) + 2 * margin,
    ]


def _arc(start, middle, end):
    # The direction is measured in SVG coordinates.
    a, b = middle[0] - start[0], middle[1] - start[1]
    c, d = end[0] - start[0], end[1] - start[1]
    cross = a * d - b * c
    if not cross:
        raise ValueError("Collinear schematic arc")
    radius = (
        math.hypot(a, b)
        * math.hypot(c, d)
        * math.hypot(a - c, b - d)
        / (2 * abs(cross))
    )
    return f"A {_num(radius)} {_num(radius)} 0 {int(a * (a - c) + b * (b - d) < 0)} {int(cross > 0)} {_pair(end)}"


_LABELS = TITLE_FIELDS | {
    "Designator",
    "Value",
    "Name",
    "NET",
    "_NETLABEL_",
    "Pin Name",
    "Pin Number",
}


def _table_offsets(sizes):
    positions = [0.0]
    for size in sizes:
        if _number(size) <= 0:
            raise ValueError("Invalid table cell size")
        positions.append(positions[-1] + size)
    return positions


def _cell_text(text, values):
    if not text.startswith("=") or values is None:
        return text
    return re.sub(
        r"\{([^{}]+)\}",
        lambda m: values.get(m[1], m[0]),
        text[1:],
    )


def _table(plot, row, pose, values):
    data = row.body
    x, y = pose.point(*_xy(data, "start"))
    theta = _number(data.get("rotation") or 0)
    local = _Pose(
        x, -y, pose.rotation + (-theta if pose.mirror else theta), pose.mirror
    )
    cols = _table_offsets(data["colSizes"])
    rows = _table_offsets(data["rowSizes"])
    cells = sorted(data["tableCell"], key=lambda c: (c["rowIndex"], c["columnIndex"]))
    occupied = set()
    for c in cells:
        i, j = c["rowIndex"], c["columnIndex"]
        end_i, end_j = i + c["rowSpan"], j + c["colSpan"]
        if not (0 <= i < end_i < len(rows) and 0 <= j < end_j < len(cols)):
            raise ValueError("Invalid table span")
        if (end_i - i) * (end_j - j) > len(cells):
            raise ValueError("Invalid table span")
        if (i, j) in occupied:
            continue
        for a in range(i, end_i):
            for b in range(j, end_j):
                if (a, b) in occupied:
                    raise ValueError("Overlapping cells")
                occupied.add((a, b))
        u, v, w, h = cols[j], rows[i], cols[end_j], rows[end_i]
        pts = [local.point(a, -b) for a, b in ((u, v), (w, v), (w, h), (u, h))]
        plot.points.extend(pts)
        plot.elements.append(
            '<path d="M ' + " L ".join(map(_pair, pts)) + ' Z" stroke-width="0.5"/>'
        )
        value = _cell_text(c.get("value") or "", values)
        if not value:
            continue
        style = c.get("fontStyle") or {}
        align = style.get("hAlign") or "LEFT"
        vertical = style.get("vAlign") or "MIDDLE"
        left = {"LEFT": u + 1, "CENTER": (u + w) / 2, "RIGHT": w - 1}[align]
        top = {"TOP": v + 1, "MIDDLE": (v + h) / 2, "BOTTOM": h - 1}[vertical]
        size = min(_number(style.get("fontSize") or 5), (h - v) * 0.8)
        body = dict(
            style,
            value=value,
            align=f"{align}_{vertical}",
            x=left,
            y=top,
            fontSize=size / 1.3,
            yAxisDirection="down",
        )
        plot.text(replace(row, body=body), local, {})


class _Plot:
    def __init__(self, project, *, source=None):
        self.source = source
        self.issues = []
        self.project = project
        self.elements = []
        self.points = []
        self.labels = []
        self.pins = []
        self.components = []
        self.warnings = []

    def warn(self, message, location):
        self.warnings.append(message)
        if self.source is not None:
            self.issues.append({"message": message, "source": location})

    def text(self, row, pose, replacements):
        body = row.body
        text = body.get("value") or ""
        if row.key[1] == "ATTR":
            key = body["key"]
            if key not in _LABELS or not (
                body.get("keyVisible") or body.get("valueVisible")
            ):
                return
            text = ": ".join(
                str(value)
                for value, visible in (
                    (key, body.get("keyVisible")),
                    (text, body.get("valueVisible")),
                )
                if visible and value
            )
        text = replacements.get((row.path, row.line), text)
        if not text or body.get("x") is None or body.get("y") is None:
            return
        if self.source and body.get("fontFamily") not in (
            None,
            "",
            "default",
            "sans-serif",
        ):
            self.warn(
                f"Using browser sans-serif for font {body['fontFamily']}",
                row.location(),
            )
        x, y = pose.point(*_xy(body))
        size = _number(body.get("fontSize") or 5) * 1.3
        if size <= 0:
            raise ValueError("Invalid text size")
        align, _, vertical = (body.get("align") or "LEFT_BOTTOM").partition("_")
        anchor = {"LEFT": "start", "CENTER": "middle", "RIGHT": "end"}[align]
        rotation = _number(body.get("rotation") or 0)
        angle = (pose.rotation + (-rotation if pose.mirror else rotation)) % 360
        flip = 90 < angle <= 270
        if flip:
            angle -= 180
        if flip != pose.mirror:
            anchor = {"start": "end", "end": "start", "middle": "middle"}[anchor]
        baseline = {"TOP": 0.85, "MIDDLE": 0.35, "BOTTOM": -0.2}.get(vertical, 0)
        for i, line in enumerate(str(text).split("\n")):
            offset = (baseline + 1.2 * i) * size
            # A conservative crop box. Browser font metrics can vary.
            width = max(1, len(line)) * size
            left = {"start": 0, "middle": -0.5, "end": -1}[anchor] * width
            corners = [
                _Pose(x, -y, angle).point(px, -py)
                for px in (left, left + width)
                for py in (offset - size, offset + 0.25 * size)
            ]
            self.points.extend(corners)
            self.labels.append(
                {"source": row.location(), "text": line, "bbox": _box(corners)}
            )
            style = (
                (' font-weight="bold"' if body.get("fontWeight") else "")
                + (' font-style="italic"' if body.get("italic") else "")
                + (' text-decoration="underline"' if body.get("underline") else "")
            )
            self.elements.append(
                f'<text transform="translate({_pair((x, y))}) rotate({_num(-angle)})" y="{_num(offset)}" font-size="{_num(size)}" text-anchor="{anchor}" stroke="white" stroke-width="0.8" paint-order="stroke" fill="#171b20"{style}>{escape(line)}</text>'
            )

    def draw(
        self,
        doc,
        pose=_Pose(),
        *,
        part=None,
        owner=None,
        replacements=None,
        attrs=None,
        values=None,
        include_properties=True,
    ):
        # Pin attributes can inherit their PART through parentId.
        excluded = set()
        if self.source and part:
            parts = {a.key[2] for a in doc.of("PART")}
            if len(parts) > 1:
                for pin in doc.of("PIN"):
                    assigned = pin.body.get("partId")
                    if assigned not in parts:
                        raise ValueError(
                            f"Missing or invalid pin part at {pin.location()}"
                        )
                    if assigned != part:
                        excluded.add(pin.key[2])
        for row in doc.atoms:
            r = row.body
            k = row.key[1]
            if part and r.get("partId") and r["partId"] != part:
                continue
            if k in ("TEXT", "ATTR"):
                if k == "ATTR":
                    if r.get("parentId") in excluded:
                        continue
                    if (owner or not include_properties) and r.get("key") not in {
                        "Pin Name",
                        "Pin Number",
                    }:
                        continue
                    if attrs:
                        row = attrs.get(r["parentId"], {}).get(r["key"], row)
                self.text(row, pose, replacements or {})
                continue

            def xy(prefix="", record=r):
                return pose.point(*_xy(record, prefix))

            width = r.get("strokeWidth") or 1
            fill = "#24282c" if r.get("fillStyle") == "SOLID" else "none"
            if k == "PIN":
                x, y = _xy(r)
                a = math.radians(_number(r.get("rotation") or 0))
                length = _number(r.get("length") or 0)
                start = pose.point(x, y)
                end = pose.point(x + length * math.cos(a), y + length * math.sin(a))
                self.pins.append(
                    {
                        "point": list(start),
                        "owner": owner.key[2] if owner else None,
                        "source": row.location(),
                    }
                )
                self.points.extend([start, end])
                if r.get("display") is False:
                    continue
                path = f"M {_pair(start)} L {_pair(end)}"
            elif k in ("LINE", "ARC"):
                start, end = xy("start"), xy("end")
                self.points.extend([start, end])
                cmd = "L " + _pair(end)
                if k == "ARC":
                    middle = xy("refer")
                    self.points.append(middle)
                    cmd = _arc(start, middle, end)
                path = "M " + _pair(start) + " " + cmd
            elif k in ("RECT", "POLY"):
                sign = 1 if r.get("yAxisDirection") == "up" else -1
                if k == "RECT":
                    u, v, w, t = (
                        _number(r[key]) for key in ("dotX1", "dotY1", "dotX2", "dotY2")
                    )
                    points = [(u, v), (w, v), (w, t), (u, t)]
                    if r.get("rotation"):
                        raise ValueError(
                            f"Unsupported rotated rectangle at {row.location()}"
                        )
                else:
                    points = [(_number(p["x"]), _number(p["y"])) for p in r["points"]]
                pts = [pose.point(x, sign * y) for x, y in points]
                if not pts:
                    raise ValueError("Empty polyline")
                self.points.extend(pts)
                path = (
                    "M "
                    + " L ".join(map(_pair, pts))
                    + (" Z" if k == "RECT" or r.get("closed") else "")
                )
            elif k == "OBJ":
                picture = embedded_art(self.project, r.get("content"))
                if not picture:
                    self.warn(f"{doc.uuid}: unsupported OBJ", row.location())
                    continue
                frame, art = picture
                x, y = xy("start")
                w, h = _number(r["width"]), _number(r["height"])
                if min(w, h) <= 0:
                    raise ValueError("Invalid artwork dimensions")
                angle = _number(r.get("rotation") or 0)
                angle = pose.rotation + (-angle if pose.mirror else angle)
                local = _Pose(x, -y, angle, pose.mirror)
                self.points.extend(local.point(u, v) for u in (0, w) for v in (0, -h))
                sign = -1 if pose.mirror else 1
                mirror = (
                    f" translate({_num(w)} 0) scale(-1 1)" if r.get("isMirror") else ""
                )
                self.elements.append(
                    f'<g transform="translate({_pair((x, y))}) rotate({_num(-angle)}) scale({sign} 1){mirror}" stroke="none">'
                    f'<svg viewBox="{frame}" width="{_num(w)}" height="{_num(h)}" preserveAspectRatio="none">{art}</svg></g>'
                )
                continue
            elif k == "ELLIPSE":
                x, y = xy("center")
                rx, ry = abs(_number(r["radiusX"])), abs(_number(r["radiusY"]))
                if not rx or not ry:
                    raise ValueError("Degenerate ellipse")
                angle = _number(r.get("rotation") or 0)
                angle = pose.rotation + (-angle if pose.mirror else angle)
                a = math.radians(angle)
                w = math.hypot(rx * math.cos(a), ry * math.sin(a))
                h = math.hypot(rx * math.sin(a), ry * math.cos(a))
                self.points.extend([(x - w, y - h), (x + w, y + h)])
                self.elements.append(
                    f'<ellipse transform="translate({_pair((x, y))}) rotate({_num(-angle)})" rx="{_num(rx)}" ry="{_num(ry)}" fill="{fill}" stroke-width="{_num(width)}"/>'
                )
                continue
            elif k == "TABLE":
                _table(self, row, pose, values)
                continue
            elif k == "CIRCLE":
                x, y = xy("center")
                radius = _number(r["radius"])
                self.points.extend([(x - radius, y - radius), (x + radius, y + radius)])
                self.elements.append(
                    f'<circle cx="{_num(x)}" cy="{_num(y)}" r="{_num(radius)}" fill="{fill}" stroke-width="{_num(width)}"/>'
                )
                continue
            else:
                if k not in {
                    "DOCHEAD",
                    "META",
                    "CANVAS",
                    "PART",
                    "ELE_PLACEHOLDER",
                    "WIRE",
                    "COMPONENT",
                }:
                    self.warn(f"{doc.uuid}: unsupported {k}", row.location())
                continue
            dash = (
                ' stroke-dasharray="4 2"'
                if r.get("strokeStyle") not in (None, "SOLID")
                else ""
            )
            self.elements.append(
                f'<path d="{path}" fill="{fill}" stroke-width="{_num(width)}"{dash}/>'
            )

    def finish(self, uid, *, margin_ratio=None):
        if not self.points:
            self.warn(f"{uid}: no drawable geometry", self.source)
        box = _box(self.points or [(0, 0)], 10)
        if margin_ratio is not None and self.points:
            box = _box(self.points)
            for i in (0, 1):
                # Give collinear and pin-only units a non-empty canvas.
                extent = max(1, box[i + 2]) * (1 + margin_ratio)
                box[i] -= (extent - box[i + 2]) / 2
                box[i + 2] = extent
        svg = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{_pair(box)}" width="{_num(box[2] * 2)}" height="{_num(box[3] * 2)}" stroke="#171b20" fill="none" font-family="sans-serif" stroke-linejoin="round" stroke-linecap="round">',
            *self.elements,
            "</svg>",
        ]
        result = Drawing(
            "\n".join(svg) + "\n",
            {
                "document": uid,
                "viewBox": box,
                "coordinates": "0.01 inch, SVG, Y down",
                "components": self.components,
                "pins": self.pins,
                "texts": self.labels,
                "diagnostics": sorted(set(self.warnings)),
            },
        )

        if self.source is not None:
            result.layout.update(
                source=self.source, issues=self.issues, font="browser sans-serif"
            )
        return result


def _source(doc, location):
    head = doc.atoms[0]
    return {
        **head.location(),
        "board": location.board_uuid,
        "digest": location.digest,
        "revision": head.body.get("version"),
    }


def _bound_project(project, owner):
    if project is not None and project is not owner:
        raise ValueError("Drawing assets must come from the object's project")
    return owner


def draw_symbol(
    symbol: Document | SchSymbol | EasyEDALibSymbol,
    part: str | None = None,
    *,
    project=None,
) -> Drawing:
    """Plot the exact native PART in local coordinates, even for placed symbols."""
    return _draw_symbol(symbol, part, project)


def _draw_symbol(symbol, part, project, *, include_properties=True, margin_ratio=None):
    source = placement = instance = None
    if isinstance(symbol, SchSymbol):
        sheet = symbol._sheet
        if sheet is None or not symbol.source.instance_path:
            raise ValueError("Select a specific schematic instance")
        if not any(item is symbol for item in sheet.symbols):
            raise ValueError("Detached schematic placement")
        comp = sheet._native.components[symbol.uuid]
        if part is not None and part != comp.part:
            raise ValueError("Expected the placed symbol part")
        project = _bound_project(project, sheet.design.project.source)
        source = _source(comp.symbol, symbol.source)
        instance, placement = sheet._native.path, comp.record.location()
        symbol, part = comp.symbol, comp.part
    elif isinstance(symbol, EasyEDALibSymbol):
        project = _bound_project(project, symbol._library.project)
        source = _source(symbol._doc, symbol.source)
        symbol = symbol._doc
        parts = symbol.of("PART")
        if part is None and len(parts) == 1:
            part = parts[0].key[2]
    if (
        not isinstance(symbol, Document)
        or symbol.kind != "SYMBOL"
        or part not in {r.key[2] for r in symbol.of("PART")}
    ):
        raise ValueError("Expected a symbol part")
    plot = _Plot(project, source=source)
    plot.draw(symbol, part=part, include_properties=include_properties)
    result = plot.finish(symbol.uuid, margin_ratio=margin_ratio)
    if source:
        result.layout["part"] = part
        if placement:
            result.layout.update(instance=instance, placement=placement)
    return result


def draw_page(
    page: Page | EasyEDASchematic | EasyEDASchematicInstance,
    *,
    references=None,
    texts=None,
    project=None,
) -> Drawing:
    """Expand one occurrence. Override references by record ID and texts by source line."""
    if isinstance(page, EasyEDASchematicInstance):
        page = page.view
    if isinstance(page, EasyEDASchematic):
        sheet, page = page, page._native
        if not page.path or page.document.uuid != sheet.uuid:
            raise ValueError("Select a specific schematic instance")
        project = _bound_project(project, sheet.design.project.source)
        plot = _Plot(project, source=_source(page.document, sheet.source))
        if page.parent and not page.overlay:
            references = {
                **{s.uuid: s.reference for s in sheet.symbols},
                **(references or {}),
            }
        texts = dict(texts or {})
        for field in sheet.variables()["texts"]:
            line = field["source"]["line"]
            if line not in texts:
                texts[line] = field["resolved"]
                if field["unresolved"]:
                    plot.warn(
                        f"{page.path}: unresolved {field['text']}", field["source"]
                    )
    elif isinstance(page, Page):
        plot = _Plot(project)
    else:
        raise TypeError("Expected a schematic page or instance")
    replacements = {
        (page.document.atoms[0].path, line): text
        for line, text in (texts or {}).items()
    }
    for key, comp in page.components.items():
        body = comp.record.body
        start = len(plot.points)
        pose = _Pose(*_xy(body), _number(body["rotation"]), bool(body.get("isMirror")))
        plot.draw(
            comp.symbol,
            pose,
            part=comp.part,
            owner=comp.record,
            values={
                k: r.body["value"]
                for k, r in comp.attrs.items()
                if isinstance(r.body.get("value"), str)
            },
        )
        ref = (references or {}).get(key, comp.ref)
        if ref and "Designator" in comp.attrs:
            attr = comp.attrs["Designator"]
            replacements[attr.path, attr.line] = ref
        plot.components.append(
            {
                "source": comp.record.location(),
                "ref": ref,
                "symbol": comp.symbol.uuid,
                "part": comp.part,
                "bbox": _box(plot.points[start:] or [pose.point(0, 0)], 1),
            }
        )
    plot.draw(page.document, replacements=replacements, attrs=page.attrs)
    if page.overlay:
        keys = {(r.body["parentId"], r.body["key"]) for r in page.document.of("ATTR")}
        for row in page.overlay.of("ATTR"):
            if (row.body["parentId"], row.body["key"]) not in keys:
                plot.text(row, _Pose(), replacements)
    result = plot.finish(page.document.uuid)
    result.layout["instance"] = page.path
    return result


def draw_footprint(doc: Document | EasyEDAFootprint) -> str | Drawing:
    """Return SVG for a raw document or a sourced Drawing for a library footprint.

    Both use local coordinates viewed from above. Mask, paste, mechanical
    layers and placement overrides are outside this preview.
    """
    source = None
    if isinstance(doc, EasyEDAFootprint):
        source = _source(doc._doc, doc.source)
        doc = doc._doc
    if not isinstance(doc, Document) or doc.kind != "FOOTPRINT":
        raise ValueError("Expected a footprint")
    view = FabView.from_footprint(doc)
    supported = (
        "BOTTOM",
        "TOP",
        "BOT_SILK",
        "TOP_SILK",
        "BOT_ASSEMBLY",
        "TOP_ASSEMBLY",
        "DRILLS",
        "SLOTS",
    )
    layers = [k for k in supported if view.layers.get(k)]
    if not layers:
        raise ValueError(
            f"Footprint has no drawable geometry at {doc.atoms[0].location()}: {view.diagnostics}"
        )
    frame = bounds(p for key in layers for item in view.layers[key] for p in item.paths)
    svg = write_svg_board(
        view,
        layers,
        frame_mm=frame,
        scale=40,
        size_unit="px",
        margin_mm=1,
        clip_to_outline=False,
    )
    if source is None:
        return svg
    diagnostics = list(view.diagnostics)
    by_id = {a.key[2]: a for a in doc.atoms}
    issues = []
    for message in diagnostics:
        row = by_id.get(message.partition(": ")[0])
        issues.append({"message": message, "source": row.location() if row else source})
    excluded = set()
    for row in doc.atoms:
        kind = row.key[1]
        layer = row.body.get("layerId")
        if kind in {"FILL", "POLY", "ARC", "LINE", "STRING", "ATTR"}:
            if layer is not None and layer != 12 and LAYERS.get(layer) not in supported:
                excluded.add(layer)
        elif layer is not None and kind not in {
            "IMAGE",
            "TEARDROP",
            "VIA",
            "PAD",
            "POUR",
            "LAYER",
            "LAYER_PHYS",
            "ACTIVE_LAYER",
            "ELE_PLACEHOLDER",
        }:
            message = f"{row.key[2]}: unsupported {kind}"
            diagnostics.append(message)
            issues.append({"message": message, "source": row.location()})
    return Drawing(
        svg,
        {
            "document": doc.uuid,
            "source": source,
            "coordinates": "mm, SVG, Y down",
            "layers": layers,
            "font": "Newstroke",
            "excluded_layer_ids": sorted(excluded),
            "origin": list(view.origin),
            "diagnostics": diagnostics,
            "issues": issues,
        },
    )


# Public SVG signatures and symbol options adapted from KiCad Monkey
# kicad_symbol_svg.py and kicad_sch_svg.py at c85d679c8de4bbba2abe9d966185f7d45cc93556.
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
@dataclass
class SymbolRenderOptions:
    """Select a one-based Pro PART in source order. Only normal style exists."""

    unit: int = 1
    style: int = 0
    include_properties: bool = False
    margin_ratio: float = 0.2


def render_symbol_svg(
    symbol: EasyEDALibSymbol | SchSymbol,
    theme=None,
    options: SymbolRenderOptions | None = None,
) -> str:
    """Render a library unit or a placed symbol as a local EasyEDA SVG preview."""
    if theme is not None:
        raise ValueError("KiCad symbol theme is unsupported")
    if options is None:
        options = SymbolRenderOptions(
            unit=symbol.unit if isinstance(symbol, SchSymbol) else 1
        )
    if not isinstance(options, SymbolRenderOptions):
        raise TypeError("Expected SymbolRenderOptions for options")
    if isinstance(symbol, EasyEDALibSymbol) and symbol._library is None:
        from .symbol_svg import standalone_svg

        return standalone_svg(symbol, options, theme)
    if options.style != 0:
        raise ValueError("Alternate symbol style is unsupported")
    if not math.isfinite(options.margin_ratio) or options.margin_ratio < 0:
        raise ValueError("Invalid margin_ratio")
    unit = options.unit
    if type(unit) is not int or unit < 1:
        raise ValueError("Expected a positive symbol unit")
    if isinstance(symbol, EasyEDALibSymbol):
        parts = symbol._doc.of("PART")
        if unit > len(parts):
            raise ValueError(f"Unknown symbol unit {unit} at {symbol.source}")
        part = parts[unit - 1].key[2]
    elif isinstance(symbol, SchSymbol):
        if unit != symbol.unit:
            raise ValueError("Expected the placed symbol unit")
        part = None
    else:
        raise TypeError("Expected a library symbol or schematic placement")
    return _draw_symbol(
        symbol,
        part,
        None,
        include_properties=options.include_properties,
        margin_ratio=options.margin_ratio,
    ).svg


def render_schematic_svg(
    schematic: EasyEDASchematic | EasyEDASchematicInstance,
    theme=None,
    options=None,
    *,
    source_path: str | Path | None = None,
    document_id: str | None = None,
    sheet_index: int = 1,
    sheet_count: int = 1,
    sheet_path: str = "/",
    sheet_instance_path: str | None = None,
    sheet_name: str = "",
    project_vars: dict | None = None,
    render_options=None,
) -> str:
    """Preview one page. Explicit identity fields must match a bound native source.

    Select a reused definition by sheet_instance_path. Nondefault sheet metadata
    validates the selected occurrence. Variables apply to native TEXT records.
    """
    for key, value in (
        ("theme", theme),
        ("options", options),
        ("render_options", render_options),
    ):
        if value is not None:
            raise ValueError(f"KiCad schematic {key} is unsupported")
    if isinstance(schematic, EasyEDASchematicInstance):
        schematic = schematic.view
    if not isinstance(schematic, EasyEDASchematic):
        raise TypeError("Expected a schematic or schematic instance")
    if schematic.design is None:
        from .schematic_svg import page_svg

        return page_svg(
            schematic,
            source_path=source_path,
            document_id=document_id,
            sheet_index=sheet_index,
            sheet_count=sheet_count,
            sheet_path=sheet_path,
            sheet_instance_path=sheet_instance_path,
            sheet_name=sheet_name,
            project_vars=project_vars,
        )
    if (
        source_path is not None
        and Path(source_path).resolve() != schematic.source_path.resolve()
    ):
        raise ValueError("Mismatched source_path")
    if document_id is not None and document_id != schematic.uuid:
        raise ValueError("Mismatched document_id")
    bound = schematic.source.instance_path
    if bound and sheet_instance_path is not None and sheet_instance_path != bound:
        raise ValueError("Mismatched sheet_instance_path")
    path = bound if sheet_instance_path is None else sheet_instance_path
    matches = [
        item
        for item in schematic.design.schematic_instances()
        if item.schematic.uuid == schematic.uuid
        and (path is None or item.sheet_instance_path == path)
    ]
    if len(matches) != 1:
        raise ValueError("Select an exact sheet_instance_path for this schematic")
    item = matches[0]
    for key, given, default, actual in (
        ("sheet_index", sheet_index, 1, item.instance_index),
        ("sheet_count", sheet_count, 1, item.sheet_count),
        ("sheet_path", sheet_path, "/", item.sheet_path),
        ("sheet_name", sheet_name, "", item.sheet_name),
    ):
        if given != default and given != actual:
            raise ValueError(f"Mismatched {key}")
    view = item.view
    values = view.variables()["definitions"]
    external = {str(k): str(v) for k, v in (project_vars or {}).items()}
    external.update({"#": str(item.instance_index), "##": str(item.sheet_count)})
    for key, value in external.items():
        values[key] = {"value": value, "source": {"section": "render"}}
    texts = {}
    for row in view._native.document.of("TEXT"):
        field = _resolve_text(row, values)
        if field:
            texts[row.line] = field["resolved"]
    return draw_page(view, texts=texts).svg
