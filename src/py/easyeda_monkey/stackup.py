"""Ordered copper and dielectric geometry from saved records or PCB_Layer.getStackup."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

COPPER = frozenset(("TOP", "SIGNAL", "PLANE", "BOTTOM"))
MIL = 0.0254


def _layers(doc, kind):
    result = {}
    for header, body in doc:
        if header["type"] != kind:
            continue
        prefix, layer = json.loads(header["id"])
        if (
            prefix != kind
            or type(layer) is not int
            or layer <= 0
            or layer in result
            or body.get("layerId", layer) != layer
        ):
            raise ValueError(f"Conflicting {kind} {header['id']}")
        result[layer] = body
    return result


def copper_ids(doc):
    """Enabled layer identifiers. Order is not a physical measurement."""
    layers = _layers(doc, "LAYER")
    if not layers:
        # Legacy in-memory design snippets lack a layer table.
        return (1, 2)
    used = {
        i: r["layerType"]
        for i, r in layers.items()
        if r.get("use") and r["layerType"] in COPPER
    }
    if not used and {1, 2}.issubset(layers) and not _layers(doc, "LAYER_PHYS"):
        return (1, 2)
    if (
        used.get(1) != "TOP"
        or used.get(2) != "BOTTOM"
        or any(t not in {"SIGNAL", "PLANE"} for i, t in used.items() if i not in (1, 2))
    ):
        raise ValueError("Invalid outer copper layers")
    phys = _layers(doc, "LAYER_PHYS")
    if used.keys() <= phys.keys():
        ordered = tuple(sorted(used, key=lambda i: phys[i]["zIndex"]))
        if ordered[0] != 1 or ordered[-1] != 2:
            raise ValueError(f"Invalid stack order {ordered}")
        return ordered
    return (1, *(i for i in used if i not in (1, 2)), 2)


@dataclass(frozen=True)
class Stackup:
    layers: tuple[int, ...]
    types: tuple[str, ...]
    copper_mm: tuple[float, ...]
    dielectric_mm: tuple[float, ...]
    source: str

    def __post_init__(self):
        """Require dimensioned interfaces also on caller-constructed stacks."""
        n = len(self.layers)
        if (
            n < 2
            or any(type(i) is not int or i <= 0 for i in self.layers)
            or len(set(self.layers)) != n
            or (self.layers[0], self.layers[-1]) != (1, 2)
            or len(self.types) != n
            or (self.types[0], self.types[-1]) != ("TOP", "BOTTOM")
            or any(k not in {"SIGNAL", "PLANE"} for k in self.types[1:-1])
            or len(self.copper_mm) != n
            or len(self.dielectric_mm) != n - 1
        ):
            raise ValueError("Incomplete copper or dielectric stack")
        if any(
            type(d) not in (int, float) or not math.isfinite(d) or d <= 0
            for d in (*self.copper_mm, *self.dielectric_mm)
        ):
            raise ValueError("Invalid copper or dielectric thickness")

    @classmethod
    def read(cls, doc, native=None):
        definitions = _layers(doc, "LAYER")
        enabled = copper_ids(doc)
        physical = _layers(doc, "LAYER_PHYS")
        if native is None:
            source = "LAYER_PHYS"
            rows = []
            for layer, row in physical.items():
                if layer not in definitions:
                    raise ValueError(f"Unidentified LAYER_PHYS {layer}")
                rows.append(
                    dict(row, layerId=layer, layerType=definitions[layer]["layerType"])
                )
            rows.sort(key=lambda r: r["zIndex"])
        else:
            source = "getStackup"
            if native.get("unit") != "mil":
                raise ValueError("Expected native stackup in mil")
            rows = native["layers"]
        layers, types, copper, dielectric = [], [], [], []
        seen = set()
        prev, last_copper = -math.inf, -math.inf
        for r in rows:
            kind = r["layerType"]
            if kind not in COPPER and kind != "SUBSTRATE":
                if r.get("kind") in ("copper", "dielectric"):
                    raise ValueError(f"Unknown stack layer {kind}")
                continue
            layer, z, size = r["layerId"], r["zIndex"], r.get("thickness")
            if (
                type(layer) is not int
                or layer <= 0
                or layer in seen
                or type(z) is not int
                or z < prev
                or (native is None and z == prev)
            ):
                raise ValueError(f"Invalid stack order at layer {layer}")
            if type(size) not in (int, float) or not math.isfinite(size) or size <= 0:
                raise ValueError(f"Missing thickness at layer {layer}")
            seen.add(layer)
            prev = z
            if layer in definitions and definitions[layer]["layerType"] != kind:
                raise ValueError(f"Layer type mismatch at {layer}")
            if layer in physical:
                saved = physical[layer]
                # getDocumentSource rounds the native mil reading to three decimals.
                if (
                    saved["zIndex"] != z
                    or type(saved.get("thickness")) not in (int, float)
                    or not math.isfinite(saved["thickness"])
                    or saved["thickness"] <= 0
                    or abs(saved["thickness"] - size) > 0.0005
                ):
                    raise ValueError(f"Stackup differs at layer {layer}")
            if kind == "SUBSTRATE":
                if len(copper) != len(dielectric) + 1:
                    raise ValueError(f"Unexpected dielectric {layer}")
                dielectric.append(size * MIL)
            else:
                if len(copper) != len(dielectric):
                    raise ValueError(f"Missing dielectric before layer {layer}")
                if z <= last_copper:
                    raise ValueError(f"Ambiguous copper order at layer {layer}")
                last_copper = z
                layers.append(layer)
                types.append(kind)
                copper.append(size * MIL)
        if (
            set(layers) != set(enabled)
            or layers[:1] != [1]
            or layers[-1:] != [2]
            or len(copper) != len(dielectric) + 1
        ):
            raise ValueError(
                f"Incomplete copper or dielectric stack {layers}, enabled {enabled}"
            )
        return cls(
            tuple(layers), tuple(types), tuple(copper), tuple(dielectric), source
        )

    def span(self, start, end):
        a, b = self.layers.index(start), self.layers.index(end)
        if a >= b:
            raise ValueError(f"Invalid span {start} to {end}")
        return self.layers[a : b + 1]

    def separation(self, start, end):
        """Copper center to copper center in mm."""
        a, b = sorted((self.layers.index(start), self.layers.index(end)))
        if a == b:
            return 0.0
        return (
            sum(self.dielectric_mm[a:b])
            + sum(self.copper_mm[a + 1 : b])
            + (self.copper_mm[a] + self.copper_mm[b]) / 2
        )


def through_span(row, layers, identity):
    """A NORMAL via is through only when explicit span fields agree."""
    if (
        row.get("viaType") != "NORMAL"
        or row.get("isBlind")
        or row.get("isBuried")
        or any(
            key in row and (type(row[key]) is not int or row[key] != expected)
            for key, expected in (
                ("startLayer", layers[0]),
                ("endLayer", layers[-1]),
                ("startLayerId", layers[0]),
                ("endLayerId", layers[-1]),
            )
        )
    ):
        raise ValueError(f"Unverified via span {identity}")
    return layers


def land_layers(row, layers):
    unused = row.get("unusedInnerLayers", [])
    if (
        not isinstance(unused, list)
        or any(type(i) is not int or i not in layers[1:-1] for i in unused)
        or len(set(unused)) != len(unused)
    ):
        raise ValueError(f"Invalid unusedInnerLayers {unused}")
    return tuple(i for i in layers if i not in unused)
