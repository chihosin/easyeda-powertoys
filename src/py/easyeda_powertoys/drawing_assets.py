"""Read the simple vector subset of embedded artwork. Never copy active XML or CSS."""

import base64
import re
from html import escape
from xml.etree import ElementTree

from .fab.svg import _num


def _static_svg(raw):
    if b"<!" in raw.replace(b"<!--", b""):
        return None
    root = ElementTree.fromstring(raw.decode("utf8"))
    if root.tag != "{http://www.w3.org/2000/svg}svg":
        return None
    frame = [float(v) for v in root.attrib["viewBox"].split()]
    if len(frame) != 4 or min(frame[2:]) <= 0:
        return None
    palette = {}
    shapes = []
    for item in root.iter():
        tag = item.tag.removeprefix("{http://www.w3.org/2000/svg}")
        if "transform" in item.attrib:
            return None
        if item is root or tag == "g":
            continue
        if tag == "style":
            for rule in (item.text or "").split("}"):
                if not rule.strip():
                    continue
                selector, _, body = rule.partition("{")
                key, _, color = body.strip().rstrip(";").partition(":")
                if not selector.strip().startswith(".") or key.strip() != "fill":
                    return None
                palette[selector.strip()[1:]] = color.strip()
            continue
        if tag not in ("path", "polygon"):
            return None
        key = "d" if tag == "path" else "points"
        if item.attrib.keys() - {key, "fill", "class", "id"}:
            return None
        fill = item.get("fill") or palette.get(item.get("class"))
        if fill is None and "class" not in item.attrib:
            fill = "#000000"
        if not re.fullmatch("#[0-9a-fA-F]{6}", fill or ""):
            return None
        value = escape(item.attrib[key])
        shapes.append(f'<{tag} {key}="{value}" fill="{fill}"/>')
    if shapes:
        return " ".join(_num(v) for v in frame), "".join(shapes)


def embedded_art(project, ref):
    if project is None or not isinstance(ref, str) or not ref.startswith("blob:"):
        return None
    for copies in project.documents.values():
        if copies[0].kind != "BLOB":
            continue
        for item in copies[0].of("BLOB"):
            if item.key[2] != ref[5:]:
                continue
            data = item.body.get("content") or ""
            header, _, encoded = data.partition(",")
            if header != "data:image/svg+xml;base64":
                return None
            try:
                return _static_svg(base64.b64decode(encoded, validate=True))
            except (ValueError, KeyError, ElementTree.ParseError):
                return None
    return None
