"""Newstroke single-line glyphs. See the bundled provenance notice."""

import json
from functools import cache
from pathlib import Path

from .paths import Pose

_IDENTITY = Pose()


@cache
def _glyphs():
    return json.loads(
        Path(__file__).with_name("newstroke.json").read_text(encoding="utf8")
    )


def strokes(
    text, origin, size, *, mirror=False, italic=False, family="default", pose=_IDENTITY
):
    """Lay out a label in native mil and return document-mm centerlines."""
    if family not in ("default", "Newstroke", "Newstroke Mono"):
        raise ValueError(f"Missing font {family}")
    align, vertical = origin.split("_")
    rows = []
    for char in text:
        index = ord(char) - 32
        if not 0 <= index < len(_glyphs()):
            raise ValueError(f"Missing glyph U+{ord(char):04X}")
        code = _glyphs()[index]
        width = ord(code[1]) - ord(code[0])
        rows.append((code, width, 22 if family == "Newstroke Mono" else width))
    unit = size / 21
    cursor = (
        -sum(advance for _, _, advance in rows)
        * {"LEFT": 0, "CENTER": 0.5, "RIGHT": 1}[align]
    )
    baseline = {"TOP": 21, "MIDDLE": 10.5, "BOTTOM": 0}[vertical]
    paths = []
    for code, width, advance in rows:
        path = []
        for i in range(2, len(code), 2):
            if code[i : i + 2] == " R":
                if len(path) > 1:
                    paths.append(tuple(path))
                path = []
                continue
            y = ord(code[i + 1]) - ord("R") - 8
            x = (
                cursor
                + (advance - width) / 2
                + ord(code[i])
                - ord(code[0])
                - (y / 8 if italic else 0)
            )
            path.append(
                pose.point((-x if mirror else x) * unit, -(y + baseline) * unit)
            )
        if len(path) > 1:
            paths.append(tuple(path))
        cursor += advance
    return tuple(paths)
