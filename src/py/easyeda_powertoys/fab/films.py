"""Analytic Gerber X1/X2 and Excellon, with metric film coordinates, Y up."""

import math
from dataclasses import dataclass
from itertools import pairwise

from . import FabView, Item
from .paths import bounds


@dataclass(frozen=True)
class Layer:
    key: str
    extension: str
    function: str
    role: str
    side: str


def artwork_layers(view: FabView, copper_ids):
    """Require an explicit stack. EasyEDA inner IDs are not physical ordinals."""
    copper = tuple(copper_ids)
    if (
        len(copper) < 2
        or copper[0] != 1
        or copper[-1] != 2
        or len(set(copper)) != len(copper)
    ):
        raise ValueError("Invalid stack order")
    layers = []
    for pos, layer in enumerate(copper, 1):
        name, ext, side = {1: ("TOP", "GTL", "Top"), 2: ("BOTTOM", "GBL", "Bot")}.get(
            layer, (f"INNER_{layer}", f"G{pos - 1}", "Inr")
        )
        if not view.layers.get(name):
            raise ValueError("Missing copper " + name)
        layers.append(
            Layer(
                name,
                ext,
                f"Copper,L{pos},{side}",
                "CONDUCTOR",
                {"Top": "TOP", "Bot": "BOTTOM", "Inr": "INTERNAL"}[side],
            )
        )
    if any(
        k.startswith("INNER_") and k not in {l.key for l in layers} for k in view.layers
    ):
        raise ValueError("Unmapped inner copper")
    for prefix, face in [("TOP", "Top"), ("BOT", "Bot")]:
        for suffix, extension, function, role in [
            ("SOLDER_MASK", "S", "Soldermask", "SOLDERMASK"),
            ("PASTE_MASK", "P", "Paste", "PASTEMASK"),
            ("SILK", "O", "Legend", "SILKSCREEN"),
        ]:
            name = f"{prefix}_{suffix}"
            if view.layers.get(name):
                layers.append(
                    Layer(
                        name,
                        "G" + face[0] + extension,
                        function + "," + face,
                        role,
                        "TOP" if face == "Top" else "BOTTOM",
                    )
                )
    if not view.layers.get("BOARD_OUTLINE"):
        raise ValueError("Missing board profile")
    layers.append(Layer("BOARD_OUTLINE", "GM1", "Profile,NP", "BOARD_OUTLINE", "ALL"))
    return layers


def drill(item: Item):
    """Recover center-line endpoints from the exact circular ends, even after rotation."""
    (path,) = item.paths
    arcs = [b.arc(a) for a, b in pairwise(path) if b.angle]
    if (
        item.plated is None
        or len(path) not in (5, 7)
        or len(arcs) != 4
        or any(abs(v.angle) != 90 for v in path if v.angle)
        or any(abs(r - arcs[0][2]) > 1e-7 for _, _, r in arcs)
    ):
        raise ValueError("Unsupported drill or route " + item.source)
    ends = []
    for x, y, _ in arcs:
        if not any(math.dist((x, y), q) < 1e-7 for q in ends):
            ends.append((x, y))
    if len(ends) != 1 + (len(path) == 7):
        raise ValueError("Unsupported hole geometry " + item.source)
    return 2 * arcs[0][2], ends


def write_excellon(view, *, origin=(0, 0)):
    tools = {"PTH": {}, "NPTH": {}}
    for layer in ("DRILLS", "SLOTS"):
        for item in view.layers[layer]:
            diameter, ends = drill(item)

            def xy(p):
                return f"X{p[0] - origin[0]:.6f}Y{origin[1] - p[1]:.6f}"

            if not 0.000001 <= diameter < 10000:
                raise ValueError("Invalid drill diameter")
            tools["PTH" if item.plated else "NPTH"].setdefault(
                f"{diameter:.6f}", []
            ).append("G85".join(map(xy, ends)))
    files = {}
    for kind, hits in tools.items():
        if hits:
            table = list(enumerate(sorted(hits), 1))
            lines = [
                "M48",
                ";TYPE=" + ("PLATED" if kind == "PTH" else "NON_PLATED"),
                "METRIC",
            ]
            lines.extend(f"T{i:02}C{d}" for i, d in table)
            lines.extend(["G90", "%", "G05"])
            for i, d in table:
                lines.extend([f"T{i:02}", *hits[d]])
            files[kind] = "\n".join([*lines, "M30", ""])
    return files


def _field(s):
    return "".join(
        c
        if c.isascii() and c.isprintable() and c not in ",*%\\"
        else (f"\\u{ord(c):04X}" if ord(c) < 65536 else f"\\U{ord(c):08X}")
        for c in s
    )


def _order(item):
    # Clear holes in a solid before drawing embedded islands, traces and lands.
    if item.fill and len(item.paths) > 1:
        x, y, u, v = bounds(item.paths[:1])
        return -(u - x) * (v - y)
    return 0


def write_gerber(view, layer: Layer, *, x2=True, origin=(0, 0), updated_ms=None):
    """One film. Masks describe openings. POURED stores exterior followed by voids."""
    items = sorted(view.layers[layer.key], key=_order)
    if not items:
        raise ValueError("Missing artwork " + layer.key)
    out = ["G04 EasyEDA PowerToys*", "%FSLAX46Y46*%", "%MOMM*%"]
    if x2:
        out.extend(
            [
                "%TF.GenerationSoftware,EasyEDA-PowerToys,EasyEDA-PowerToys*%",
                f"%TF.FileFunction,{layer.function}*%",
                f"%TF.FilePolarity,{'Negative' if layer.role == 'SOLDERMASK' else 'Positive'}*%",
            ]
        )

        out.append("%TF.SameCoordinates*%")
        if updated_ms is not None:
            from datetime import UTC, datetime

            when = datetime.fromtimestamp(updated_ms // 1000, UTC).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            out.append(f"%TF.CreationDate,{when}*%")

    def n(x):
        if not math.isfinite(x) or abs(x) >= 9999.9999995:
            raise ValueError("Outside 4.6 format")
        # Stabilize floating point roundoff at half-grid ties before rounding to nm.
        return round(round(x * 1e12) / 1e6)

    def point(p):
        return (n(p.x - origin[0]), n(origin[1] - p.y))

    function = {"CONDUCTOR": "Conductor", "BOARD_OUTLINE": "Profile"}.get(
        layer.role, "Material"
    )
    tools = {}
    for item in items:
        if not item.paths or any(len(p) < 2 for p in item.paths):
            raise ValueError("Empty artwork at " + item.source)
        if item.width < 0 or (not item.fill or item.width) and n(item.width) <= 0:
            raise ValueError("Invalid aperture width at " + item.source)
        if item.width and n(item.width) not in tools:
            code = 10 + len(tools)
            tools[n(item.width)] = code
            if x2:
                out.append(f"%TA.AperFunction,{function}*%")
            out.append(f"%ADD{code}C,{item.width:.6f}*%")
            if x2:
                out.append("%TD*%")
    out.extend(["%LPD*%", "G75*", "G01*"])

    def draw(item, path, region=False):
        try:
            draw_contour(path, region)
        except ValueError as error:
            x, y, u, v = bounds([path])
            detail = f"{layer.key} {item.source}"
            if item.pin:
                detail += f" pin {item.pin}"
            detail += (
                f" at board XY ({(x + u) / 2:.9g}, {-(y + v) / 2:.9g}) mm,"
                f" bounds {u - x:.7g} x {v - y:.7g} mm"
            )
            if item.kind == "opening":
                detail += (
                    " after expansion. Check the pad expansion against the 1 nm"
                    " film grid and compare with the native mask"
                )
            raise ValueError(f"{error} on {detail}") from error

    def draw_contour(path, region):
        x, y = point(path[0])
        out.append(f"X{x}Y{y}D02*")
        count = 0
        for a, b in pairwise(path):
            u, v = point(b)
            if (u, v) == (x, y):
                if abs(b.angle) > 180:
                    raise ValueError("Arc collapsed on film grid")
                continue
            if b.angle:
                cx, cy, _ = b.arc(a)
                i, j = n(cx - origin[0]) - x, n(origin[1] - cy) - y
                if i == j == 0:
                    raise ValueError("Arc radius below film resolution")
                out.extend(
                    ["G03*" if b.angle > 0 else "G02*", f"X{u}Y{v}I{i}J{j}D01*", "G01*"]
                )
            else:
                out.append(f"X{u}Y{v}D01*")
            x, y = u, v
            count += 1
        if not count or region and (count < 2 or (x, y) != point(path[0])):
            raise ValueError("Degenerate or open film contour")

    for item in items:
        copper = layer.role == "CONDUCTOR"
        component = item.kind in ("pad_land", "opening") and "/" in item.source
        if x2 and copper:
            out.append(f"%TO.N,{_field(item.net)}*%")
        if x2 and component:
            ref = _field(item.source.split("/")[0])
            if item.pin and copper and layer.side != "INTERNAL":
                out.append(f"%TO.P,{ref},{_field(item.pin)}*%")
            out.append(f"%TO.C,{ref}*%")
        if item.fill:
            if x2:
                out.append(
                    f"%TA.AperFunction,{'ViaPad' if item.kind == 'via_land' else function}*%"
                )
            for index, path in enumerate(item.paths):
                if index == 1:
                    out.append("%LPC*%")
                out.append("G36*")
                draw(item, path, True)
                out.append("G37*")
            if len(item.paths) > 1:
                out.append("%LPD*%")
        if item.width:
            out.append(f"D{tools[n(item.width)]}*")
            for path in item.paths:
                draw(item, path)
        if x2 and (copper or component or item.fill):
            out.append("%TD*%")
    return "\n".join([*out, "M02*", ""])
