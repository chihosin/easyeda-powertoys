"""Build a synthetic two-layer test coupon for offline review, in mils.

The 24 channels fan out from a square footprint through resistors to a
common return. Use this fixture only for drawings and simulation.
"""

import argparse
import json
import math
from pathlib import Path

from easyeda_powertoys import Project
from easyeda_powertoys.copper import CopperBoard
from easyeda_powertoys.fab import FabView
from easyeda_powertoys.fab.svg import write_svg_board


def rotate(x, y, degrees):
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    return round(x * c - y * s, 5), round(x * s + y * c, 5)


def make_project(folder):
    folder.mkdir()
    manifest = folder / "orbit.eprj3"
    profile = {
        "boards": {"b": {"title": "Orbit", "uuid": "b"}},
        "pcbs": {"p": {"board": "b", "uuid": "p"}},
    }
    manifest.write_text(json.dumps({"profile": profile}))
    rows = []

    def add(kind, uid=None, **body):
        head = {"type": kind}
        if kind != "DOCHEAD":
            head["id"] = (
                json.dumps(uid) if isinstance(uid, list) else uid or f"id{len(rows)}"
            )
        rows.append(json.dumps(head) + "||" + json.dumps(body) + "|")

    def pad(number, xy, width, height):
        add(
            "PAD",
            str(number),
            num=str(number),
            layerId=1,
            centerX=xy[0],
            centerY=xy[1],
            padAngle=0,
            plated=False,
            specialPad=[],
            padOffsetX=0,
            padOffsetY=0,
            relativeAngle=0,
            topSolderExpansion=2,
            bottomSolderExpansion=2,
            topPasteExpansion=0,
            defaultPad={"padType": "RECT", "width": width, "height": height},
            hole={"holeType": "ROUND", "width": 0, "height": 0},
        )

    def part(ref, footprint, xy, angle, nets):
        add("COMPONENT", ref, layerId=1, x=xy[0], y=xy[1], angle=angle, locked=False)
        for key, value in (("Designator", ref), ("Footprint", footprint)):
            add(
                "ATTR",
                parentId=ref,
                key=key,
                value=value,
                keyVisible=False,
                valueVisible=False,
            )
        for i, net in enumerate(nets, 1):
            add("PAD_NET", ["PAD_NET", ref, str(i), str(i)], padNet=net)

    def line(a, b, width, layer=3, net=""):
        add(
            "LINE",
            layerId=layer,
            netName=net,
            startX=a[0],
            startY=a[1],
            endX=b[0],
            endY=b[1],
            width=width,
        )

    def silk(text, xy, size, angle=0):
        add(
            "STRING",
            layerId=3,
            text=text,
            x=xy[0],
            y=xy[1],
            angle=angle,
            fontFamily="Newstroke",
            fontSize=size,
            origin="CENTER_MIDDLE",
            strokeWidth=size / 6,
            italic=False,
            mirror=False,
        )

    def circle(xy, radius, width, layer=3):
        add("POLY", layerId=layer, path=["CIRCLE", *xy, radius], width=width)

    def via(xy):
        add(
            "VIA",
            viaType="NORMAL",
            centerX=xy[0],
            centerY=xy[1],
            viaDiameter=36,
            holeDiameter=16,
            netName="GND",
            topSolderExpansion=-20,
            bottomSolderExpansion=-20,
        )

    add("DOCHEAD", docType="FOOTPRINT", uuid="resistor")
    add("META", "META", title="Resistor")
    pad(1, (-49, 0), 52, 76)
    pad(2, (49, 0), 52, 76)
    add("DOCHEAD", docType="FOOTPRINT", uuid="hub")
    add("META", "META", title="Hub")
    channels = [f"CH{i:02d}" for i in range(1, 25)]
    pins = []
    for i in range(24):
        side = i // 6 * 90
        pin = rotate(168, (i % 6 - 2.5) * 43, side)
        pins.append(pin)
        pad(i + 1, pin, 24 if side % 180 else 64, 64 if side % 180 else 24)
    pad(25, (0, 0), 190, 190)

    add("DOCHEAD", docType="PCB", uuid="p")
    add("CANVAS", "CANVAS", originX=0, originY=0, unit="mm")
    stack = [
        (5, "TOP_SOLDER_MASK", 0.5),
        (1, "TOP", 1.4),
        (361, "SUBSTRATE", 59),
        (2, "BOTTOM", 1.4),
        (6, "BOT_SOLDER_MASK", 0.5),
    ]
    for z, (n, name, t) in enumerate(
        stack
        + [
            (3, "TOP_SILK", 0),
            (4, "BOT_SILK", 0),
            (7, "TOP_PASTE_MASK", 0),
            (8, "BOT_PASTE_MASK", 0),
            (11, "BOARD_OUTLINE", 0),
        ]
    ):
        add(
            "LAYER",
            ["LAYER", n],
            layerId=n,
            layerName=name,
            layerType=name,
            use=n != 361,
            locked=False,
        )
        if t:
            add("LAYER_PHYS", ["LAYER_PHYS", n], zIndex=z, thickness=t)
    for net in [*channels, "GND"]:
        add("NET", ["NET", net], retLine=True)
    circle((0, 0), 800, 4, 11)
    part("U1", "hub", (0, 0), 0, [*channels, "GND"])
    # Tie the nine vias under the exposed pad together on the bottom.
    for x in (-54, 0, 54):
        for y in (-54, 0, 54):
            via((x, y))
        line((x, -54), (x, 54), 30, 2, "GND")
    line((-54, 0), (54, 0), 30, 2, "GND")

    # Each spoke returns through a via to the ring on the back.
    for i, (net, pin) in enumerate(zip(channels, pins, strict=True)):
        angle = i * 15 - 37.5
        side = i // 6 * 90

        def radial(radius, offset=0, angle=angle):
            return rotate(radius, offset, angle)

        ref = f"R{i + 1}"
        part(ref, "resistor", radial(545), angle, [net, "GND"])
        a = rotate(237, (i % 6 - 2.5) * 43, side)
        b = rotate(337, 0, angle + 6)
        c = radial(425)
        for p, q in ((pin, a), (a, b), (b, c), (c, radial(496))):
            line(p, q, 15, 1, net)
        line(radial(594), radial(655), 22, 1, "GND")
        via(radial(655))
        line(radial(655), rotate(655, 0, angle + 15), 34, 2, "GND")
        if i % 6 == 3:
            line((0, 0), radial(655), 34, 2, "GND")
        for offset in (-48, 48):
            line(radial(500, offset), radial(590, offset), 7)
        silk(ref, radial(404), 26, angle - 90 if 0 < angle < 180 else angle + 90)
    for angle in (45, 135, 225, 315):
        pos = rotate(707, 0, angle)
        add("FILL", layerId=12, path=[["CIRCLE", *pos, 35]], width=0, fillStyle="SOLID")
        circle(pos, 51, 6)
    circle((0, 0), 776, 5)
    for i in range(120):
        a = i * 3
        if abs(a % 90 - 45) > 6:
            line(
                rotate(741 if i % 5 == 0 else 756, 0, a),
                rotate(775, 0, a),
                8 if i % 5 == 0 else 4,
            )
    for a in (0, 90, 180, 270):
        line(rotate(187, 130, a), rotate(187, 187, a), 8)
        line(rotate(187, 187, a), rotate(130, 187, a), 8)
    silk("ORBIT", (0, 299), 54)
    silk("24 CH", (0, -297), 39)
    silk("U1", (-284, 0), 37, 90)
    circle((221, -129), 10, 8)
    (folder / "orbit.epcb2").write_text("\n".join(rows) + "\n")
    return manifest


def render(project, folder):
    view = FabView.from_project(project, "b")
    if view.diagnostics:
        raise ValueError(view.diagnostics)
    for name, layers, colors in [
        (
            "copper",
            ["BOARD_SUBSTRATE", "BOTTOM", "TOP", "DRILLS"],
            ["#152944", "#50bfff", "#ffa857", "#081624"],
        ),
        (
            "board",
            ["BOARD_SUBSTRATE", "TOP", "SOLDERMASK_FILM_TOP", "TOP_SILK", "DRILLS"],
            ["#002627", "#ffd176", "#007760", "#effff9", "#081624"],
        ),
    ]:
        styles = {k: {"color": v} for k, v in zip(layers, colors, strict=True)}
        svg = write_svg_board(view, layers, styles=styles, size_unit="px", scale=24)
        (folder / f"{name}.svg").write_text(svg)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    out = parser.parse_args().output
    out.mkdir()
    source = make_project(out / "source")
    project = Project.read(source)
    render(project, out)
    copper = CopperBoard.from_project(project)
    audit = copper.audit()
    print(
        json.dumps(
            {
                "pads": len(copper.pads),
                "tracks": len(copper.traces),
                "vias": len(copper.vias),
                "shorts": len(audit["shorts"]),
                "disconnected_nets": len(audit["disconnected"]),
                "open_ends": len(audit["open_ends"]),
            },
            indent=2,
        )
    )
