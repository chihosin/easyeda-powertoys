"""Generate non-electrical drawings in the board's document coordinate system."""

from __future__ import annotations

import math
from collections import defaultdict

from . import FabView, Item
from .paths import MIL, Pose, Vertex, aperture, bounds
from .text import strokes

FAMILIES = {"D": "DIODES", "C": "CAPACITORS", "L": "INDUCTORS", "R": "RESISTORS"}
KEYS = (
    "CUTOUTS",
    *(
        f"{name}_{side}"
        for name in (
            "PIN1",
            *FAMILIES.values(),
            "ASSEMBLY_OUTLINES",
            "ASSEMBLY_DESIGNATORS",
            "PAD_LABELS",
        )
        for side in ("TOP", "BOTTOM")
    ),
)


def _symbol_marks(project, device):
    if not device:
        return {}
    (meta,) = project.documents[device][0].of("META")
    symbol = meta.body.get("attributes", {}).get("Symbol")
    if not symbol:
        return {}
    fields = defaultdict(dict)
    for atom in project.documents[symbol][0].of("ATTR"):
        body = atom.body
        if body["key"] in {"Pin Name", "Pin Number"}:
            fields[body["parentId"]][body["key"]] = str(body["value"]).strip().upper()
    mapping = {}
    for pin in fields.values():
        if set(pin) == {"Pin Name", "Pin Number"}:
            number = pin["Pin Number"]
            if mapping.setdefault(number, pin["Pin Name"]) != pin["Pin Name"]:
                raise ValueError(f"Conflicting symbol names for {symbol}/{number}")
    return mapping


def _passive(family, pins, names, mark):
    ends = list(pins)
    if len(ends) != 2:
        return None
    if mark is not None:
        if mark not in pins or family not in ("D", "C"):
            raise ValueError("Invalid polarity override")
        marked = [mark]
    else:
        valid = (
            {"K", "CATHODE", "-", "NEG"} if family == "D" else {"+", "POS", "POSITIVE"}
        )
        marked = [pin for pin in ends if names.get(pin, pin) in valid]
    if family == "D" and len(marked) != 1:
        return None
    if len(marked) == 1:
        ends.sort(key=lambda pin: pin != marked[0])
    (x, y), (u, v) = [pins[pin] for pin in ends]
    d = math.hypot(u - x, v - y)
    if d <= 1e-6:
        return None
    h = min(0.48, d * 0.21) / d
    shapes = {
        "R": [
            [
                (0, 0),
                (0.2, 0),
                (0.27, -1),
                (0.38, 1),
                (0.5, -1),
                (0.62, 1),
                (0.73, -1),
                (0.8, 0),
                (1, 0),
            ]
        ],
        "C": [
            [(0, 0), (0.42, 0)],
            [(0.42, -1), (0.42, 1)],
            [(0.58, -1), (0.58, 1)],
            [(0.58, 0), (1, 0)],
        ],
        "D": [
            [(0, 0), (1, 0)],
            [(0.34, -1), (0.34, 1)],
            [(0.34, 0), (0.68, -1), (0.68, 1), (0.34, 0)],
        ],
        "L": [
            [
                (0, 0),
                (0.125, 0),
                (0.375, 0, 180),
                (0.625, 0, 180),
                (0.875, 0, 180),
                (1, 0),
            ]
        ],
    }[family]
    if family == "C" and len(marked) == 1:
        shapes.extend([[(0.18, -0.72), (0.34, -0.72)], [(0.26, -1.05), (0.26, -0.39)]])

    def point(t, b, a=0):
        return Vertex(
            x + t * (u - x) - b * h * (v - y), y + t * (v - y) + b * h * (u - x), a
        )

    return tuple(tuple(point(*p) for p in path) for path in shapes)


def virtual_view(
    project,
    board=None,
    *,
    plan=None,
    polarity=None,
    references=None,
    classification=None,
    pin1_pad=None,
):
    """Derive seventeen layers. Polarity maps designators to cathode or positive pad numbers."""
    from ..assembly import apply_variant, read_assembly
    from ..pcb import PCB

    if polarity is not None and (
        not isinstance(polarity, dict)
        or not all(isinstance(value, str) and value for value in polarity.values())
    ):
        raise ValueError("Polarity must map references to pin numbers")
    conf = dict(polarity or {})
    parts = read_assembly(project, board)
    if plan is not None:
        parts = apply_variant(parts, plan)
    omitted = {p.ref for p in parts if p.fit == "dnp"}
    fitted = {p.ref for p in parts} - omitted
    if references is not None:
        if not references or not references <= fitted:
            raise ValueError("Select fitted footprints")
        omitted |= fitted - references
    if (classification is not None or pin1_pad is not None) and (
        references is None or len(references) != 1
    ):
        raise ValueError("Overrides require one selected footprint")
    view = FabView.from_project(project, board)
    pcb = PCB(project, board)
    view.layers.update({key: [] for key in KEYS})
    for item in view.layers["BOARD_CUTOUTS"] + view.layers["SLOTS"]:
        view.layers["CUTOUTS"].append(
            Item(item.source, "cutout", item.paths, 0.1, False)
        )
    bodies = defaultdict(list)
    for layer in (
        "TOP",
        "BOTTOM",
        "TOP_ASSEMBLY",
        "BOT_ASSEMBLY",
        "TOP_SILK",
        "BOT_SILK",
    ):
        for item in view.layers.get(layer, ()):
            if "/emv1" in item.source and item.kind == "graphic":
                continue
            if "/" in item.source and item.kind in ("pad_land", "graphic", "fill"):
                bodies[item.source.split("/", 1)[0]].extend(item.paths)
    for ref, atom in sorted(pcb.parts.items()):
        if ref in omitted:
            continue
        b = atom.body
        props = pcb.attrs[atom.key[2]]
        side = "BOTTOM" if b["layerId"] == 2 else "TOP"
        pose = Pose(b["x"] * MIL, -b["y"] * MIL, b["angle"], side == "BOTTOM")
        lib = project.documents[props["Footprint"].body["value"]][0]

        def add(kind, paths, *, side=side, source=ref, width=0.1, pin="", label=""):
            if paths:
                view.layers[f"{kind}_{side}"].append(
                    Item(
                        source,
                        "virtual",
                        tuple(paths),
                        width,
                        False,
                        pin=pin,
                        label=label,
                    )
                )

        def label(text, x, y, size, pose=pose):
            return strokes(
                text, "CENTER_MIDDLE", size / MIL, mirror=pose.bottom, pose=Pose(x, y)
            )

        pins = {}
        for pad in sorted(lib.of("PAD"), key=lambda a: a.key[2]):
            pin = str(pad.body["num"])
            if not pin:
                continue
            x, y, _ = pose.point(pad.body["centerX"], pad.body["centerY"])
            source = f"{ref}/{pad.key[2]}"
            if pin == ("1" if pin1_pad is None else pin1_pad):
                add(
                    "PIN1",
                    [aperture(x, y, 0.32, 0.32, 0, "ROUND")],
                    source=source,
                    pin=pin,
                )
            add(
                "PAD_LABELS",
                label(pin, x, y, 0.28),
                source=source,
                pin=pin,
                label=pin,
                width=0.05,
            )
            pins[pin] = None if pin in pins else (x, y)
        if pin1_pad is not None and not pins.get(pin1_pad):
            raise ValueError("Expected one matching Pin 1 pad")
        frame = bodies[ref]
        if frame:
            x, y, u, v = bounds(frame)
            cx, cy = (x + u) / 2, (y + v) / 2
            add(
                "ASSEMBLY_OUTLINES",
                [aperture(cx, cy, u - x + 0.3, v - y + 0.3, 0, "RECT")],
            )
        else:
            cx, cy = pose.x, pose.y
            view.diagnostics.append(f"{ref}: missing body geometry")
        add("ASSEMBLY_DESIGNATORS", label(ref, cx, cy, 0.64), label=ref)
        family = (classification or ref).rstrip("0123456789")
        if family in FAMILIES:
            device = props.get("Device")
            names = (
                _symbol_marks(project, device.body["value"])
                if device and family in ("D", "C")
                else {}
            )
            mark = conf.pop(ref, None)
            paths = _passive(family, pins, names, mark) if all(pins.values()) else None
            if mark is not None and not paths:
                raise ValueError("Polarity requires two distinct terminals")
            if paths:
                add(FAMILIES[family], paths)
            else:
                view.diagnostics.append(f"{ref}: unresolved terminals or polarity")
    if conf:
        raise ValueError(f"Unused polarity overrides: {sorted(conf)}")
    return view
