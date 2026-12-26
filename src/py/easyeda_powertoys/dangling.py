"""Find open ends of native PCB tracks independently of ratsnest and DRC."""

from __future__ import annotations

import math
from collections import defaultdict
from itertools import pairwise

from ._desktop import EasyEDAError
from .layout import (
    _MIL_MM,
    _inside,
    _native_path,
    _number,
    _point_segment_distance,
    _rotation,
)
from .layout_copper import _rings

_TOLERANCE_MIL = 0.15  # Native track and pad positions are rounded to 0.1 mil.


def _ends(line: dict) -> tuple[tuple, tuple]:
    return (line["StartX"], line["StartY"]), (line["EndX"], line["EndY"])


def _continues(point: tuple, back: tuple, other: dict) -> bool:
    a, b = _ends(other)
    if _point_segment_distance(point, a, b) > other["LineWidth"] / 2 + _TOLERANCE_MIL:
        return False
    return continues(point, back, a, b, _TOLERANCE_MIL)


def continues(point, back, a, b, tolerance):
    """After contact is established, reject a collinear run confined to the incoming ray."""
    dx, dy = point[0] - back[0], point[1] - back[1]
    length = math.hypot(dx, dy)
    offsets = [(x - point[0], y - point[1]) for x, y in (a, b)]
    if all(abs(x * dy - y * dx) <= tolerance * length for x, y in offsets):
        # Coincident or overlapping copper pointing back into the same track
        # provides no continuation at its exposed end.
        return any(x * dx + y * dy > tolerance * length for x, y in offsets)
    return True


def _distance_to_ring(point: tuple, ring: list) -> float:
    return min(_point_segment_distance(point, a, b) for a, b in pairwise(ring))


def _pad_contact(pad: dict):
    shape, *dimensions = pad["Pad"]
    if shape == "POLYGON":
        ring = _native_path(dimensions[0])
        if len(ring) < 3:
            raise ValueError("Unsupported polygon pad")
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        return lambda point, margin: (
            _inside(point, ring) or _distance_to_ring(point, ring) <= margin
        )
    width, height = dimensions[:2]
    if (
        shape not in {"RECT", "OVAL", "ELLIPSE"}
        or not all(map(_number, (width, height, pad.get("Rotation"))))
        or min(width, height) <= 0
        or (shape == "RECT" and any(dimensions[2:]))
        or (shape == "ELLIPSE" and width != height)
    ):
        raise ValueError("Unsupported pad shape")

    def contains(point: tuple, margin: float) -> bool:
        x, y = _rotation(point[0] - pad["X"], point[1] - pad["Y"], -pad["Rotation"])
        if shape == "RECT":
            return (
                math.hypot(max(0, abs(x) - width / 2), max(0, abs(y) - height / 2))
                <= margin
            )
        radius = min(width, height) / 2
        # An oval is a capsule. The same formula handles a circular land.
        return (
            math.hypot(
                max(0, abs(x) - (width / 2 - radius)),
                max(0, abs(y) - (height / 2 - radius)),
            )
            <= radius + margin
        )

    return contains


def _pour_contact(point: tuple, margin: float, rings: list) -> bool:
    x, y = point
    winding = 0
    for ring, (left, bottom, right, top), sign in rings:
        if left <= x <= right and bottom <= y <= top and _inside(point, ring):
            winding += sign
        if (
            left - margin <= x <= right + margin
            and bottom - margin <= y <= top + margin
            and _distance_to_ring(point, ring) <= margin
        ):
            return True
    return bool(winding)


def scan_dangling(board: dict) -> dict:
    """Report each straight copper line with an end that has no same-net contact."""
    copper = [l["layerId"] for l in board["stackup"]["layers"] if l["kind"] == "copper"]
    unsupported = {name: count for name, count in board["unsupported"].items() if count}
    if copper != [1, 2]:
        unsupported["copper_layers"] = copper

    tracks = defaultdict(list)
    pads = defaultdict(list)
    vias = defaultdict(list)
    pours = defaultdict(list)
    uncertain = defaultdict(list)
    total = sum(line["Layer"] in copper for line in board["lines"])
    checked = 0
    issues = []
    if not unsupported:
        for line in board["lines"]:
            layer, net = line["Layer"], line["Net"] or ""
            if layer not in copper:
                continue
            start, end = _ends(line)
            if (
                start == end
                or not all(map(_number, (*start, *end, line["LineWidth"])))
                or line["LineWidth"] <= 0
            ):
                uncertain[layer, net].append(line["PrimitiveId"])
                continue
            tracks[layer, net].append(line)
        for pad in board["pads"]:
            layer, net = pad["Layer"], pad["Net"] or ""
            if layer == 12 and pad.get("Metallization") is True and pad.get("Hole"):
                layers = copper
            else:
                layers = [layer] if layer in copper else []
            layers = [layer for layer in layers if (layer, net) in tracks]
            if not layers:
                continue
            try:
                contact = _pad_contact(pad)
            except (IndexError, TypeError, ValueError, KeyError):
                for layer in layers:
                    uncertain[layer, net].append(pad["PrimitiveId"])
                continue
            for layer in layers:
                pads[layer, net].append(contact)
        for via in board["vias"]:
            for layer in copper:
                key = layer, via["Net"] or ""
                if key not in tracks:
                    continue
                if (
                    via["ViaType"] == 0
                    and not via.get("DesignRuleBlindViaName")
                    and all(map(_number, (via["X"], via["Y"], via["Diameter"])))
                    and via["Diameter"] > 0
                ):
                    vias[key].append(via)
                else:
                    uncertain[key].append(via["PrimitiveId"])
        definitions = {p["PrimitiveId"]: p for p in board.get("pours", [])}
        filled = {p["PourPrimitiveId"]: p for p in board.get("poured", [])}
        if len(definitions) != len(board.get("pours", [])) or len(filled) != len(
            board.get("poured", [])
        ):
            unsupported["ambiguous_pour_ids"] = True
        if filled.keys() - definitions.keys():
            unsupported["unknown_pours"] = sorted(filled.keys() - definitions.keys())
        for id_, pour in definitions.items():
            key = pour["Layer"], pour["Net"] or ""
            if key not in tracks:
                continue
            row = filled.get(id_, {})
            fills = row.get("fills", [])
            if (
                row.get("Layer") != key[0]
                or not fills
                or any(f["fill"] is not True or f["width"] != 0 for f in fills)
            ):
                uncertain[key].append(id_)
                continue
            try:
                geometry = _rings([{"id": id_, "paths": f["path"]} for f in fills])
                if not all(rings for _, rings in geometry):
                    raise ValueError("Empty pour contour")
                pours[key].extend(rings for _, rings in geometry)
            except (EasyEDAError, ValueError):
                uncertain[key].append(id_)

    for key, lines in sorted(tracks.items()):
        if unsupported or key in uncertain:
            continue
        checked += len(lines)
        unique = {}
        for line in sorted(
            lines, key=lambda line: (-line["LineWidth"], line["PrimitiveId"])
        ):
            unique.setdefault(tuple(sorted(_ends(line))), line)
        reported = set()
        for line in unique.values():
            a, b = _ends(line)
            margin = line["LineWidth"] / 2 + _TOLERANCE_MIL
            open_ends = []
            for end, back in ((a, b), (b, a)):
                if (
                    any(
                        other is not line and _continues(end, back, other)
                        for other in unique.values()
                    )
                    or any(contact(end, margin) for contact in pads[key])
                    or any(
                        math.dist(end, (via["X"], via["Y"]))
                        <= via["Diameter"] / 2 + margin
                        for via in vias[key]
                    )
                    or any(_pour_contact(end, margin, rings) for rings in pours[key])
                ):
                    continue
                if end not in reported:
                    open_ends.append(end)
                    reported.add(end)
            if open_ends:
                issues.append(
                    {
                        "primitive_id": line["PrimitiveId"],
                        "net": key[1],
                        "layer": key[0],
                        "length_mm": round(math.dist(a, b) * _MIL_MM, 6),
                        "open_ends_mil": [list(point) for point in open_ends],
                        "locked": line["PrimitiveLock"],
                    }
                )

    return {
        "status": "partial" if unsupported or uncertain else "complete",
        "lines": total,
        "checked_lines": checked,
        "issue_count": len(issues),
        "issues": issues,
        "unsupported": unsupported,
        "uncertain_groups": [
            {"layer": layer, "net": net, "primitive_ids": sorted(ids)}
            for (layer, net), ids in sorted(uncertain.items())
        ],
    }
