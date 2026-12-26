"""Fabrication artwork derived from saved records, in document mm with Y down."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

from .paths import (
    MIL,
    Path,
    Pose,
    aperture,
    expansion_mil,
    film_spec,
    native_path,
    pad_stack,
    profile,
)
from .text import strokes

LAYERS = {
    1: "TOP",
    2: "BOTTOM",
    3: "TOP_SILK",
    4: "BOT_SILK",
    5: "TOP_SOLDER_MASK",
    6: "BOT_SOLDER_MASK",
    7: "TOP_PASTE_MASK",
    8: "BOT_PASTE_MASK",
    9: "TOP_ASSEMBLY",
    10: "BOT_ASSEMBLY",
    11: "BOARD_OUTLINE",
}


def saved_board(source, board=None):
    """Resolve a saved board without silently dropping edits or changing selection."""
    from ..easyeda_design import EasyEDADesign, StaleDesignError
    from ..easyeda_pcb import EasyEDAPcb
    from ..easyeda_project import EasyEDAProject
    from ..eprj3 import Project, inventory

    if isinstance(source, EasyEDAPcb):
        if source.design.pcb is not source:
            raise StaleDesignError("Detached PCB")
        source = source.design
    if isinstance(source, EasyEDADesign):
        source.assert_current()
        if source.pcb is None or (board is not None and source.board_uuid != board):
            raise ValueError("Wrong or missing PCB")
        if (
            source._edits
            or source._board_patch is not None
            or source.project._candidate is not None
            or getattr(source.pcb, "_geometry", None) is not None
            or (
                getattr(source, "_schematic_edit", None) is not None
                and source._schematic_edit.preview()["actions"]
            )
        ):
            raise ValueError("Save and verify pending edits before fabrication")
        project = source.project.source
        board = source.board_uuid
        if source.pcb.uuid != project.board(board).pcb.uuid:
            raise ValueError("Mismatched PCB identity")
    else:
        project = source.source if isinstance(source, EasyEDAProject) else source
        if not isinstance(project, Project):
            raise TypeError("Expected a saved project, design or PCB")
        if inventory(project.manifest.parent) != project.files:
            raise StaleDesignError("Changed project")
    return project, project.board(board).uuid


@dataclass(frozen=True)
class Item:
    source: str
    kind: str
    paths: tuple[Path, ...]
    width: float = 0
    fill: bool = True
    net: str = ""
    pin: str = ""
    plated: bool | None = None
    label: str = ""


@dataclass
class FabView:
    layers: dict[str, list[Item]]
    origin: tuple[float, float] = (0, 0)
    diagnostics: list[str] = field(default_factory=list)
    silk_issues: list[dict] = field(default_factory=list)

    @classmethod
    def from_project(
        cls, project, board=None, *, allow_missing_outline=False, diagnostic=False
    ):
        return cls._from_project(
            project,
            board,
            allow_missing_outline=allow_missing_outline,
            diagnostic=diagnostic,
        )

    @classmethod
    def _from_project(
        cls,
        project,
        board=None,
        *,
        allow_missing_outline=False,
        diagnostic=False,
        silk_font=None,
        review_silk=False,
    ):
        from ..eprj3 import Project
        from ..pcb import PCB

        if not isinstance(project, Project):
            project, board = saved_board(project, board)
        pcb = PCB(project, board)

        def records(doc):
            return {(a.key[1], a.key[2]): a.body for a in doc.atoms}

        libs = {
            k: records(c[0])
            for k, c in project.documents.items()
            if c[0].kind == "FOOTPRINT"
        }
        return cls._build(
            records(pcb.doc),
            libs,
            footprint=False,
            allow_missing_outline=allow_missing_outline,
            diagnostic=diagnostic,
            silk_font=silk_font,
            review_silk=review_silk,
        )

    @classmethod
    def from_footprint(cls, doc):
        if doc.kind != "FOOTPRINT":
            raise ValueError("Expected a footprint")
        records = {(a.key[1], a.key[2]): a.body for a in doc.atoms}
        return cls._build(records, {}, footprint=True)

    @classmethod
    def from_records(cls, records, libs, *, diagnostic=False):
        return cls._build(records, libs, footprint=False, diagnostic=diagnostic)

    @classmethod
    def _build(
        cls,
        records,
        libs,
        *,
        footprint,
        allow_missing_outline=False,
        diagnostic=False,
        silk_font=None,
        review_silk=False,
    ):
        layers = {}
        rules = {}
        attrs = {}
        nets = {}
        for (kind, key), row in records.items():
            if kind == "LAYER" and row["use"]:
                n = json.loads(key)[1]
                if n in LAYERS:
                    layers[n] = LAYERS[n]
                elif row["layerType"] in ("SIGNAL", "PLANE"):
                    layers[n] = f"INNER_{n}"
            elif kind == "RULE" and row.get("ruleState") == "DEFAULT":
                name = json.loads(key)[1]
                if name in ("PASTE", "SOLDER"):
                    if name in rules:
                        raise ValueError(f"Ambiguous {name} expansion")
                    rules[name] = row["ruleContext"]
            elif kind == "ATTR":
                attrs[row["parentId"], row["key"]] = row["value"]
            elif kind == "PAD_NET":
                nets[tuple(json.loads(key)[1:])] = row["padNet"]
        if footprint:
            layers = {k: LAYERS[k] for k in (1, 2, 3, 4, 9, 10, 11)}
        canvas = records.get(("CANVAS", "CANVAS"), {})
        view = cls(
            {k: [] for k in [*layers.values(), "BOARD_CUTOUTS", "DRILLS", "SLOTS"]},
            (canvas.get("originX", 0) * MIL, -canvas.get("originY", 0) * MIL),
        )
        edges = []
        edge_widths = set()
        copper = [n for n in layers if n in (1, 2) or n >= 15]
        if not footprint and len(copper) > 2:
            from ..stackup import copper_ids

            copper = list(
                copper_ids(
                    [({"type": k, "id": key}, v) for (k, key), v in records.items()]
                )
            )

        def emit(n, item):
            if n not in layers:
                raise ValueError(f"Missing layer {n} at {item.source}")
            view.layers[layers[n]].append(item)

        def draw(kind, key, row, pose, ref=""):
            if (
                kind == "IMAGE"
                and (review_silk or silk_font is not None)
                and row.get("layerId") in (3, 4)
            ):
                side = "top" if pose.layer(row["layerId"]) == 3 else "bottom"
                view.silk_issues.append(
                    {"id": key, "side": side, "reason": "unsupported IMAGE"}
                )
                return
            if kind in ("IMAGE", "TEARDROP"):
                view.diagnostics.append(f"{key}: unsupported {kind}")
            if kind not in ("POLY", "LINE", "ARC", "FILL", "STRING", "ATTR"):
                return
            if kind == "ATTR" and not (
                row.get("keyVisible") or row.get("valueVisible")
            ):
                return
            n = pose.layer(row["layerId"])
            if footprint and 5 <= n <= 8:
                return
            if n not in layers and n not in LAYERS and n != 12:
                return
            net = row.get("netName", "")
            if kind in ("STRING", "ATTR"):
                label = (
                    row["text"]
                    if kind == "STRING"
                    else ": ".join(
                        str(row[k]) for k in ("key", "value") if row[k + "Visible"]
                    )
                )
                if ref and n in (9, 10):
                    label = ref
                at = pose.point(row["x"], row["y"])
                font = Pose(at.x, at.y, pose.rotation(row["angle"]), pose.bottom)
                try:
                    if row.get("reverse"):
                        raise ValueError("Reverse text")
                    if (
                        silk_font is not None
                        and kind == "STRING"
                        and not ref
                        and n in (3, 4)
                    ):
                        from .typeface import silk_paths

                        contours = silk_paths(silk_font, row, font)
                        emit(n, Item(key, "silk_target", contours, label=label))
                        return
                    paths = strokes(
                        label,
                        row["origin"],
                        row["fontSize"],
                        mirror=row["mirror"],
                        italic=row["italic"],
                        family=row["fontFamily"],
                        pose=font,
                    )
                except (ValueError, KeyError) as error:
                    if silk_font is not None and n in (3, 4):
                        view.silk_issues.append(
                            {
                                "id": key,
                                "side": "top" if n == 3 else "bottom",
                                "text": label,
                                "reason": str(error),
                            }
                        )
                    else:
                        view.diagnostics.append(f"{key}: {error}")
                    return
                if paths:
                    emit(
                        n,
                        Item(
                            key,
                            "text",
                            paths,
                            row["strokeWidth"]
                            * MIL
                            * (1.5 if row.get("bold", False) else 1),
                            False,
                            label=label,
                        ),
                    )
                return
            width = row["width"] * MIL
            if kind == "FILL":
                if row["fillStyle"] != "SOLID":
                    raise ValueError(f"Non-solid fill {key}")
                parts = row["path"]
                if parts and not isinstance(parts[0], list):
                    parts = [parts]
                paths = tuple(native_path(p, pose) for p in parts)
                if n == 12:
                    for p, raw in zip(paths, parts, strict=True):
                        view.layers["DRILLS" if raw[0] == "CIRCLE" else "SLOTS"].append(
                            Item(key, "cutout", (p,), width, plated=False)
                        )
                else:
                    emit(n, Item(key, "fill", paths, width, net=net))
                return
            if kind == "POLY":
                raw = row["path"]
            else:
                op = ["L"] if kind == "LINE" else ["ARC", row["angle"]]
                raw = [row["startX"], row["startY"], *op, row["endX"], row["endY"]]
            path = native_path(raw, pose)
            if n == 11:
                edge_widths.add(width or 0.1)
                edges.append(path)
            else:
                emit(
                    n,
                    Item(
                        key,
                        "route" if n in copper else "graphic",
                        (path,),
                        width or (10 * MIL if n in (5, 6) else 0.1),
                        False,
                        net,
                    ),
                )

        def land(key, row, pose, net, via=False):
            xy = pose.point(row["centerX"], row["centerY"])
            if via:
                if row["viaType"] != "NORMAL" or row.get("ruleName"):
                    raise ValueError(f"Unresolved via span {key}")
                specs = {}
                base = {
                    "padType": "ROUND",
                    "width": row["viaDiameter"],
                    "height": row["viaDiameter"],
                }
                hole = {
                    "holeType": "ROUND",
                    "width": row["holeDiameter"],
                    "height": row["holeDiameter"],
                }
                through = True
            else:
                base = row["defaultPad"]
                enabled, specs = pad_stack(row, pose, copper)
                hole = row["hole"]
                through = row["layerId"] == 12
            angle = pose.rotation(row.get("padAngle", 0))
            pin = row.get("num", "")
            plated = via or row["plated"]
            if hole and (hole["width"] or hole["height"]):
                at = pose.point(
                    row["centerX"] + row.get("padOffsetX", 0),
                    row["centerY"] + row.get("padOffsetY", 0),
                )
                path = aperture(
                    at.x,
                    at.y,
                    hole["width"] * MIL,
                    hole["height"] * MIL,
                    pose.rotation(row.get("padAngle", 0) + row.get("relativeAngle", 0)),
                    hole["holeType"],
                )
                view.layers["SLOTS" if hole["holeType"] == "SLOT" else "DRILLS"].append(
                    Item(
                        key,
                        "via" if via else "pad",
                        (path,),
                        net=net,
                        pin=pin,
                        plated=plated,
                    )
                )
            for n in copper if via else enabled:
                spec = film_spec(specs.get(n, base))

                def shape(expand, spec=spec):
                    if spec["padType"] == "POLYGON":
                        if expand < 0:
                            from .paths import bounds

                            x, y, u, v = bounds([native_path(spec["path"], pose)])
                            if min(u - x, v - y) <= -2 * expand:
                                return None, 0
                        if expand < 0 or row["padAngle"]:
                            raise ValueError(
                                f"Unsupported polygon offset or angle at {key}"
                            )
                        return native_path(spec["path"], pose), 2 * expand
                    w, h = (
                        spec["width"] * MIL + 2 * expand,
                        spec["height"] * MIL + 2 * expand,
                    )
                    if min(w, h) <= 0:
                        return None, 0
                    return aperture(
                        xy.x,
                        xy.y,
                        w,
                        h,
                        angle,
                        spec["padType"],
                        max(0, spec.get("radius", 0) * MIL + expand),
                    ), 0

                path, _ = shape(0)
                if path is None:
                    raise ValueError(f"Invalid land {key}")
                # Native films flash mechanical lands before NPTH drilling.
                emit(
                    n,
                    Item(
                        key,
                        "via_land" if via else "pad_land",
                        (path,),
                        net=net,
                        pin=pin,
                    ),
                )
                if n not in (1, 2):
                    continue
                for film, target in (("SOLDER", n + 4), ("PASTE", n + 6)):
                    if (
                        footprint
                        or target not in layers
                        or (through and film == "PASTE")
                    ):
                        continue
                    expansion = expansion_mil(row, pose, n, rules, film, via)
                    if expansion is None:
                        view.diagnostics.append(
                            f"{key}: missing {film} expansion on {n}"
                        )
                        continue
                    path, width = shape(expansion * MIL)
                    if path:
                        emit(
                            target,
                            Item(key, "opening", (path,), width, net=net, pin=pin),
                        )

        from ..plane import planes

        for plane in planes(records):
            contours = tuple(native_path(p) for p in plane.path)
            emit(plane.layer_id, Item(plane.uuid, "fill", contours, net=plane.net_name))

        fills = {
            json.loads(k)[1]: r["pourFill"]
            for (t, k), r in records.items()
            if t == "POURED"
        }
        for (kind, key), row in records.items():
            if kind == "COMPONENT":
                ref = attrs[key, "Designator"]
                if row["layerId"] not in (1, 2):
                    raise ValueError(f"Invalid side {ref}")
                pose = Pose(
                    row["x"] * MIL, -row["y"] * MIL, row["angle"], row["layerId"] == 2
                )
                for (typ, local), body in libs[attrs[key, "Footprint"]].items():
                    source = f"{ref}/{local}"
                    if typ == "PAD":
                        land(source, body, pose, nets.pop((key, body["num"], local)))
                    elif typ != "ATTR":
                        draw(typ, source, body, pose, ref)
            elif kind == "VIA":
                land(key, row, Pose(), row["netName"], True)
            elif kind == "POUR":
                saved = fills.pop(key, [])
                if not saved:
                    view.diagnostics.append(f"{key}: missing saved fill")
                if (
                    diagnostic
                    and any(f["fill"] for f in saved)
                    and row["pourType"]["fineness"] == 0
                ):
                    view.diagnostics.append(f"{key}: zero fineness, omitted saved fill")
                    continue
                for fill in saved:
                    solid = fill["fill"]
                    width = (
                        row["pourType"]["fineness"] * MIL
                        if solid
                        else fill["strokeWidth"] * 10 * MIL
                    )
                    if (
                        width <= 0
                        or (solid and fill["strokeWidth"])
                        or not fill["path"]
                    ):
                        raise ValueError(f"Invalid fill {key}")
                    paths = tuple(native_path(p, scale=10) for p in fill["path"])
                    if solid and any(
                        math.dist(path[0][:2], path[-1][:2]) > 0.0001 for path in paths
                    ):
                        raise ValueError(f"Open copper contour {key}")
                    emit(
                        row["layerId"],
                        Item(key, "pour", paths, width, solid, row["netName"]),
                    )
            elif kind == "PAD":
                land(key, row, Pose(), row.get("netName", ""))
            else:
                draw(kind, key, row, Pose())
        for key in sorted(fills):
            view.diagnostics.append(f"{key}: orphaned saved fill")
        if len(edge_widths) > 1:
            view.diagnostics.append("Mixed profile widths")
        if nets or fills and not diagnostic:
            raise ValueError("Orphaned saved fill or pad link")
        if allow_missing_outline and not edges:
            view.diagnostics.append("No board outline. Unclipped drawing.")
            view.layers.setdefault("BOARD_OUTLINE", [])
        for i, p in enumerate(
            () if footprint or allow_missing_outline and not edges else profile(edges)
        ):
            emit(11, Item("profile", "outline", (p,), min(edge_widths), False))
            if i:
                view.layers["BOARD_CUTOUTS"].append(Item("profile", "cutout", (p,)))
        for items in view.layers.values():
            items.sort(key=lambda item: (item.source, item.kind))
        return view


def __getattr__(name):
    # Fabrication imports this module for the saved artwork parser.
    if name == "Fab":
        from .fab import Fab

        return Fab
    if name == "BakeVirtualLayersOptions":
        from .bake import BakeVirtualLayersOptions

        return BakeVirtualLayersOptions
    if name in {"FabFile", "FabOutput", "FabOmitted"}:
        from . import output

        return getattr(output, name)
    raise AttributeError(name)
