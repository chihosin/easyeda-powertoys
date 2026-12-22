"""Explicit Pro PLANE regions. A PLANE layer alone never implies copper."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .eprj3 import decode


@dataclass(frozen=True)
class PlaneRegion:
    uuid: str
    layer_id: int
    net_name: str
    path: tuple[tuple, ...]


def _path(raw):
    # PLANE vertices use mil coordinates and tenths of a degree. POURED
    # contours instead use 10 mil coordinates and degrees.
    if not isinstance(raw, list) or len(raw) < 6:
        raise ValueError("Missing plane path")
    data = raw.copy()
    for i, value in enumerate(data):
        if value == "ARC":
            if (
                i + 3 >= len(data)
                or type(data[i + 1]) not in (int, float)
                or not 0 < abs(data[i + 1]) < 3600
            ):
                raise ValueError("Invalid plane arc")
            data[i + 1] /= 10
        elif value != "L" and (
            type(value) not in (int, float) or not math.isfinite(value)
        ):
            raise ValueError("Unsupported plane path")
    if data[:2] != data[-2:]:
        raise ValueError("Open plane contour")
    return tuple(data)


def planes(records):
    active = {
        decode(key)[1]
        for (kind, key), body in records.items()
        if kind == "LAYER"
        and body.get("use") is True
        and body.get("layerType") == "PLANE"
    }
    seen = set()
    for (kind, key), body in records.items():
        if kind != "LAYER_FILL":
            continue
        tag, layer = decode(key)
        if tag != kind or type(layer) is not int or layer not in active:
            raise ValueError("Missing or inactive plane layer")
        active.remove(layer)
        for item in body["fill"]:
            uid = item.get("id")
            net = item.get("netName")
            if (
                not isinstance(uid, str)
                or not uid
                or uid in seen
                or item.get("layerId") != layer
                or item.get("fillStyle", "PLANE") != "PLANE"
                or not isinstance(net, str)
                or not net
                or item.get("width") != 0
                or not item.get("path")
                or item.get("isBridgingCopper")
                or item.get("networkList")
            ):
                raise ValueError(f"Unsupported or ambiguous plane region {uid!r}")
            seen.add(uid)
            yield PlaneRegion(uid, layer, net, tuple(_path(p) for p in item["path"]))


def document_planes(doc):
    selected = {}
    for h, row in doc:
        if h["type"] in ("LAYER_FILL", "LAYER"):
            key = (h["type"], h["id"])
            if key in selected:
                raise ValueError("Duplicate plane record")
            selected[key] = row
    return {p.uuid: p for p in planes(selected)}


def plane_shape(region):
    from shapely import Polygon

    from .design import path_points

    shape = Polygon()
    for path in region.path:
        points = path_points(list(path))
        if len(points) < 4:
            raise ValueError("Degenerate plane contour")
        contour = Polygon(points)
        if not contour.is_valid:
            raise ValueError("Invalid plane contour")
        shape = shape.symmetric_difference(contour)
    if shape.is_empty or not shape.is_valid:
        raise ValueError("Invalid plane copper")
    return shape
