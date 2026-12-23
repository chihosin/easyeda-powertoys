"""Generate a synthetic saved PCB stream and explicit solver settings."""

import json

from .artifacts import stage


def coupon(out, pair=False, width=2.2, spacing=5.0, density=2):
    if (
        density not in (2, 3, 4, 5)
        or not 0 < width < 10
        or (pair and not width < spacing < 20 - width)
    ):
        raise ValueError("Invalid coupon geometry")
    with stage(out) as directory:
        folder = directory / "source"
        folder.mkdir()
        profile = {
            "boards": {"b": {"title": "Line", "uuid": "b"}},
            "pcbs": {"p": {"board": "b", "uuid": "p"}},
        }
        (folder / "line.eprj3").write_text(json.dumps({"profile": profile}))
        rows = []

        def add(kind, key=None, **body):
            head = {"type": kind}
            if kind != "DOCHEAD":
                head["id"] = (
                    json.dumps([kind, key]) if key is not None else f"e{len(rows)}"
                )
            rows.append(json.dumps(head) + "||" + json.dumps(body) + "|")

        add("DOCHEAD", docType="PCB", uuid="p")
        add("CANVAS", "canvas", originX=0, originY=0, unit="mm")
        for z, (n, name, t) in enumerate(
            [
                (5, "TOP_SOLDER_MASK", 0.01),
                (1, "TOP", 0.035),
                (361, "SUBSTRATE", 1.0),
                (2, "BOTTOM", 0.035),
                (6, "BOT_SOLDER_MASK", 0.01),
                (11, "BOARD_OUTLINE", 0),
            ]
        ):
            add(
                "LAYER",
                n,
                layerId=n,
                layerType=name,
                layerName=name,
                use=n != 361,
                locked=False,
            )
            if t:
                add("LAYER_PHYS", n, zIndex=z, thickness=t / 0.0254)
        add(
            "POLY",
            layerId=11,
            width=1,
            path=["R", 0, 0, 60 / 0.0254, 20 / 0.0254, 0, 0],
        )
        top = (
            [("P", 10 + spacing / 2), ("N", 10 - spacing / 2)] if pair else [("P", 10)]
        )
        for net, y in [*top, ("GND", 10)]:
            add("NET", net, retLine=True)
            add(
                "LINE",
                layerId=2 if net == "GND" else 1,
                netName=net,
                startX=-1 / 0.0254,
                endX=61 / 0.0254,
                startY=(y - 20) / 0.0254,
                endY=(y - 20) / 0.0254,
                width=(20 if net == "GND" else width) / 0.0254,
            )
        (folder / "line.epcb2").write_text("\n".join(rows) + "\n")
        ports = [
            dict(
                type="msl",
                net=net,
                side=side,
                y_mm=y,
                width_mm=width,
                length_mm=20,
                feed_mm=10,
                plane_mm=15,
                role=end + ("+" if net == "P" else "-"),
                **{"return": "GND"},
            )
            for side, end in [("left", "near"), ("right", "far")]
            for net, y in top
        ]
        settings = {
            "variant": "synthetic bare coupon",
            "ports": ports,
            "materials": {
                "copper": "PEC",
                "source": "ideal reference",
                "plating_mm": 0.025,
                "epsilon_r": [3.66],
                "dielectric_S_m": [0.0],
                "band_hz": [1e9, 3e9],
            },
            "mesh": {
                "air_step_mm": 1 / density,
                "max_step_mm": [1 / density, 0.5 / density, 1 / (density + 1)],
                "air_mm": [0, 0, 0, 0, 0, 7],
                "boundaries": ["PML_8", "PML_8", "MUR", "MUR", "PEC", "MUR"],
                "max_growth": 1.5,
                "max_cells": 3000000,
                "max_bytes": 1500000000,
            },
            "analysis": {
                "mode": "pair" if pair else "two",
                "reference_ohm": 50,
                "frequencies_hz": [1e9 + 250e6 * i for i in range(9)],
                "steps": 16000,
                "end_ratio": 1e-5,
            },
            "field_heights_mm": [1.0],
        }
        (directory / "settings.json").write_text(json.dumps(settings, indent=2))
