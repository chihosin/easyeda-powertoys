# Public API and CSV conventions adapted from KiCad Monkey fab/fab.py,
# c85d679c8de4bbba2abe9d966185f7d45cc93556.
# Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""In-memory fabrication packages for a saved EasyEDA Pro board."""

from __future__ import annotations

import csv
import io
import math
import re
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

from ..assembly import (
    BOM_FIELDS,
    apply_variant,
    bom_rows,
    placement_rows,
    read_assembly,
)
from ..stackup import Stackup, copper_ids
from . import LAYERS, FabView
from ._fab_micro_step import FabMicroStepOptions
from ._micro_step import MicroStepStats
from .board import Fabrication
from .films import Layer, artwork_layers, write_excellon, write_gerber
from .output import FabFile, FabOmitted, FabOutput, require_leaf_filename
from .svg import write_svg_board
from .virtual import KEYS

_NAMES = {
    "BOARD_OUTLINE": "PROFILE",
    "TOP_SILK": "TOPOVERLAY",
    "BOT_SILK": "BOTTOMOVERLAY",
    "TOP_PASTE_MASK": "TOPPASTE",
    "BOT_PASTE_MASK": "BOTTOMPASTE",
    "TOP_SOLDER_MASK": "TOPSOLDER",
    "BOT_SOLDER_MASK": "BOTTOMSOLDER",
}
_COLORS = {
    "BOARD_OUTLINE": "#111827",
    "BOTTOM": "#2563EB",
    "TOP": "#DC2626",
    "BOT_SILK": "#0284C7",
    "TOP_SILK": "#D97706",
    "TOP_SOLDER_MASK": "#16A34A",
    "BOT_SOLDER_MASK": "#15803D",
}
_ROLES = {
    "CONDUCTOR": "conductor",
    "BOARD_OUTLINE": "profile",
    "SILKSCREEN": "silkscreen",
    "PASTEMASK": "paste",
    "SOLDERMASK": "solder_mask",
    "DOCUMENT": "document",
}


def _fixed(options, **defaults):
    for key, value in options.items():
        if key not in defaults or value != defaults[key]:
            raise ValueError(f"Unsupported Pro fabrication option {key}={value!r}")


def _flag(options, name, default=False):
    value = options.pop(name, default)
    if type(value) is not bool:
        raise ValueError(f"Expected a boolean for {name}")
    return value


def _stem(name):
    require_leaf_filename(name)
    return name


def _mapping(options, name):
    value = options.pop(name, {})
    if not isinstance(value, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in value.items()
    ):
        raise ValueError(f"Expected a string mapping for {name}")
    return value.items()


def _keys(value):
    if not isinstance(value, (tuple, list)) or not all(
        isinstance(k, str) for k in value
    ):
        raise ValueError("Expected layer names")
    return tuple(key.upper() for key in value)


def _origin(view, options):
    datum = options.pop("datum", "user")
    offset = options.pop("offset_nm", (0, 0))
    if (
        datum not in ("absolute", "user")
        or not isinstance(offset, (tuple, list))
        or len(offset) != 2
        or not all(type(v) is int and abs(v) < 2**63 for v in offset)
    ):
        raise ValueError(
            "Expected user or absolute datum and two integer offsets in nm"
        )
    x, y = view.origin if datum == "user" else (0, 0)
    return (x - offset[0] * 1e-6, y + offset[1] * 1e-6)


def _date(options, default=None):
    if "creation_date" not in options:
        return default
    text = options.pop("creation_date")
    if not isinstance(text, str) or not text:
        raise ValueError("Expected ISO 8601 creation_date")
    value = datetime.fromisoformat(text)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return int(value.timestamp() * 1000)


def _csv(name, role, header, rows):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return FabFile(
        name,
        buf.getvalue().encode(),
        role=role,
        count=len(rows),
        status="written" if rows else "empty",
    )


class _SavedView(FabView):
    """Allow both Pro's .view.layers and the shared .view() request."""

    def __init__(self, view, check):
        super().__init__(view.layers, view.origin, view.diagnostics)
        self._check = check

    def __call__(self, **options) -> FabView:
        _fixed(
            options,
            geometry="saved",
            copies="flatten",
            variant="applied",
            variations="unique_id",
            degenerate_strokes="draw",
            unconnected_inner_lands="draw",
            hidden_component_texts="omit",
            outline_arcs="exact",
            merge_net_ties=False,
            edge_cutouts="saved",
        )
        self._check()
        return self


class Fab(Fabrication):
    """Saved Pro artwork with named outputs and an optional complete assembly plan."""

    def __init__(self, pcb, *, variant=None, stem=None):
        from ..easyeda_pcb import _LAYER_NAMES

        if pcb.design is None:
            raise ValueError("A saved project is required")
        super().__init__(pcb)
        self._stem = _stem(
            Path(self._project.board(self.board).title).stem or "board"
            if stem is None
            else stem
        )
        self._plan = (
            pcb.assembly_plan(variant)
            if isinstance(variant, str)
            else deepcopy(variant)
        )
        if variant is not None:
            self._parts()
        self.view = _SavedView(self.view, self._check)
        self._names = dict(_NAMES)
        self._native = {
            name.upper(): LAYERS[n] for n, name in _LAYER_NAMES.items() if n in LAYERS
        }
        if any(key.startswith("INNER_") for key in self.view.layers):
            for i, layer in enumerate(copper_ids(self._rows())[1:-1], 1):
                self._names[f"INNER_{layer}"] = f"MID{i}"
                self._native[f"IN{i}.CU"] = f"INNER_{layer}"
        self._native.update({key: layer for layer, key in self._names.items()})

    @classmethod
    def from_pcb(cls, pcb, *, variant=None, stem=None):
        return cls(pcb, variant=variant, stem=stem)

    def _rows(self):
        return [(a.header, a.body) for a in self._doc.atoms]

    def _parts(self):
        parts = (
            read_assembly(self._project, self.board)
            if self._doc.of("COMPONENT")
            else ()
        )
        return parts if self._plan is None else apply_variant(parts, self._plan)

    def _output(self, *files, omitted=()):
        return FabOutput(
            files, omitted=omitted, source_root=self._project.manifest.parent
        )

    def _artwork(self, keys, virtual_options):
        self._check()
        if not set(keys).intersection(KEYS):
            if virtual_options:
                raise ValueError("Select a virtual layer for virtual options")
            return self.view
        return self.virtual_view(plan=self._plan, **(virtual_options or {}))

    def to_svg(self, *, virtual_options=None, **options) -> FabOutput:
        return self._svg(False, virtual_options, options)

    def to_layer_svgs(self, *, virtual_options=None, **options) -> FabOutput:
        return self._svg(True, virtual_options, options)

    def _svg(self, separate, virtual_options, options):
        keys = _keys(options.pop("layers", ())) or tuple(
            self._names.get(k, k) for k in self.view.layers if k != "BOARD_CUTOUTS"
        )
        view = self._artwork(keys, virtual_options)
        colors = {} if separate else _COLORS.copy()
        for name, color in _mapping(options, "layer_colours"):
            colors[self._native.get(name.upper(), name.upper())] = color
        scale = options.pop("scale", 1)
        if type(scale) not in (int, float) or not math.isfinite(scale) or scale <= 0:
            raise ValueError("Expected a positive finite scale")
        cfg = {
            "scale": scale,
            "mirror": _flag(options, "mirror"),
            "clip_to_outline": _flag(options, "clip_to_outline"),
            "clip_holes_from_copper": _flag(options, "clip_holes"),
            "include_metadata": _flag(options, "metadata"),
        }
        _fixed(
            options,
            degenerate_strokes="draw",
            hidden_component_texts="omit",
            annotations=(),
        )

        def render(group, key=None):
            layers = [self._native.get(k, k) for k in group]
            if set(layers) - view.layers.keys():
                raise ValueError("Unknown artwork layer")
            styles = {
                k: {"color": colors.get(k, "#111827" if separate else "#374151")}
                for k in layers
            }
            data = write_svg_board(view, layers, styles=styles, **cfg).encode()
            return FabFile(
                f"{self._stem}_{key}.svg" if key else f"{self._stem}.svg",
                data,
                key=key,
                role="layer_svg" if key else "board_svg",
                count=sum(len(view.layers[k]) for k in layers),
            )

        if separate:
            return self._output(*(render([key], key) for key in keys))
        return self._output(render(keys))

    def to_gerbers(self, *, virtual_options=None, **options) -> FabOutput:
        stem = _stem(options.pop("stem", self._stem))
        virtual = _keys(options.pop("virtual_layers", ()))
        if set(virtual) - set(KEYS):
            raise ValueError("Unknown virtual layer")
        view = self._artwork(virtual, virtual_options)
        x2 = _flag(options, "x2_attributes", True)
        profile = _flag(options, "profile", True)
        cutouts = _flag(options, "profile_cutouts", False)
        origin = _origin(view, options)
        updated = _date(options)
        same = options.pop("same_coordinates", None)
        if same is not None and (
            not isinstance(same, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]+", same)
        ):
            raise ValueError("Invalid coordinate system identifier")
        extensions = {}
        for k, v in _mapping(options, "extensions"):
            key = k.strip().upper()
            ext = v.strip().lstrip(".")
            if (
                not key
                or not ext
                or ".." in ext
                or any(c.isspace() for c in ext)
                or extensions.setdefault(key, ext) != ext
            ):
                raise ValueError("Invalid extension")
            require_leaf_filename(ext)
        _fixed(
            options,
            decimal_digits=6,
            degenerate_strokes="draw",
            unconnected_inner_lands="draw",
            pad_masters=False,
            drill_guide=False,
            drill_drawing=False,
            keepout=False,
            mechanical_layers=(),
        )
        layers = artwork_layers(view, copper_ids(self._rows()))
        layers.extend(
            Layer(k, f"GM{KEYS.index(k) + 2}", "Other," + k, "DOCUMENT", "ALL")
            for k in virtual
        )
        files = []
        omitted = []
        for layer in layers:
            key = self._names.get(layer.key, layer.key)
            if key == "PROFILE" and not profile:
                continue
            ext = extensions.get(key, extensions.get(layer.extension, layer.extension))
            if extensions.get(layer.extension, ext) != ext:
                raise ValueError(f"Conflicting Gerber extensions for {key}")
            name = f"{stem}.{ext}"
            items = view.layers[layer.key]
            if not items:
                omitted.append(FabOmitted("gerber", name, "Empty virtual layer"))
                continue
            selected = view
            if key == "PROFILE" and not cutouts:
                items = items[:1]
                selected = FabView(view.layers | {layer.key: items}, view.origin)
            text = write_gerber(
                selected, layer, x2=x2, origin=origin, updated_ms=updated
            )
            if same:
                text = text.replace(
                    "%TF.SameCoordinates*%", f"%TF.SameCoordinates,{same}*%"
                )
            files.append(
                FabFile(
                    name,
                    text.encode(),
                    key=key,
                    role=_ROLES[layer.role],
                    count=len(items),
                )
            )
        return self._output(*files, omitted=omitted)

    def to_nc_drill(self, **options) -> FabOutput:
        self._check()
        stem = _stem(options.pop("stem", self._stem))
        origin = _origin(self.view, options)
        digits = options.pop("decimal_digits", 4)
        if type(digits) is not int or not 1 <= digits <= 6:
            raise ValueError("Expected 1 to 6 decimal places")
        rout = _flag(options, "board_edge_rout", True)
        _fixed(options)
        files = []
        omitted = []
        if rout:
            omitted.append(
                FabOmitted(
                    "nc_drill",
                    f"{stem}-BoardEdgeRout.TXT",
                    "No saved cutter path in Pro artwork",
                )
            )
        if any(
            type(i.plated) is not bool
            for k in ("DRILLS", "SLOTS")
            for i in self.view.layers[k]
        ):
            raise ValueError("Cannot split drills without an explicit plating value")
        for plated in (True, False):
            for key, role in (("DRILLS", "round"), ("SLOTS", "slot")):
                hits = [i for i in self.view.layers[key] if i.plated is plated]
                if not hits:
                    continue
                view = FabView({"DRILLS": [], "SLOTS": [], key: hits}, self.view.origin)
                text = write_excellon(view, origin=origin)["PTH" if plated else "NPTH"]
                text = re.sub(
                    r"(?<=[XY])-?\d+\.\d+", lambda m: f"{float(m[0]):.{digits}f}", text
                )
                if any(
                    a == b
                    for a, b in re.findall(r"^(X.+?)G85(X.+)$", text, re.MULTILINE)
                ):
                    raise ValueError("Drill precision collapses a slot")
                label = role.title() + "Holes-" if self.view.layers["SLOTS"] else ""
                name = f"{stem}-{label}{'Plated' if plated else 'NonPlated'}.TXT"
                files.append(
                    FabFile(
                        name,
                        text.encode(),
                        role=role,
                        plated=plated,
                        span=("TOP", "BOTTOM"),
                        count=len(hits),
                    )
                )
        return self._output(*files, omitted=omitted)

    def to_ipc2581(self, *, virtual_options=None, **options) -> FabOutput:
        from xml.etree import ElementTree as ET

        from .ipc2581 import read_ipc2581, write_ipc2581

        stem = _stem(options.pop("stem", self._stem))
        virtual = _keys(options.pop("virtual_layers", ()))
        if set(virtual) - set(KEYS):
            raise ValueError("Unknown virtual layer")
        view = self._artwork(virtual, virtual_options)
        if virtual:
            view = FabView(
                {k: v for k, v in view.layers.items() if k not in KEYS or k in virtual},
                view.origin,
            )
        updated = _date(options, self._doc.atoms[0].body.get("updateTime"))
        if type(updated) is not int:
            raise ValueError("Missing board update time")
        _fixed(
            options,
            outline_arcs="exact",
            degenerate_strokes="draw",
            merge_net_ties=False,
            negative_standoffs="zero",
            edge_cutouts="fold",
        )
        raw = write_ipc2581(
            view, Stackup.read(self._rows()), self._parts(), updated, origin=view.origin
        )
        root = read_ipc2581(raw)
        # Keep the step identifier consistent in all three IPC references.
        for tag, attribute in (
            ("StepRef", "name"),
            ("Step", "name"),
            ("BomHeader", "assembly"),
        ):
            for element in root.iterfind(f".//{{*}}{tag}"):
                element.set(attribute, stem)
        raw = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        count = len(root.findall(".//{*}LayerFeature/{*}Set"))
        return self._output(FabFile(f"{stem}.cvg", raw, role="ipc2581", count=count))

    def to_bom(self, **options) -> FabOutput:
        self._check()
        _fixed(options)
        parts = bom_rows(
            self._parts(), grouped=True, fields=(*BOM_FIELDS, "Description")
        )
        rows = [
            [
                ",".join(sorted(p["Designator"].split(","))),
                p["Quantity"],
                p["Comment"],
                p["Footprint"],
                p["Description"],
            ]
            for p in parts
        ]
        return self._output(
            _csv(
                f"BOM for {self._stem}.csv",
                "bom",
                ["Designators", "Quantity", "Comment", "Footprint", "Description"],
                rows,
            )
        )

    def to_pnp(self, **options) -> FabOutput:
        self._check()
        units = options.pop("units", "mm")
        if units not in ("mm", "mil"):
            raise ValueError("Expected mm or mil")
        _fixed(options)
        parts = self._parts()
        desc = {p.ref: p.fields.get("Description", "") for p in parts}
        rows = [
            [
                p["Designator"],
                p["Footprint"],
                f"{p['Mid X']:.4f}",
                f"{p['Mid Y']:.4f}",
                p["Layer"] + "Layer",
                f"{p['Rotation']:.2f}",
                p["Comment"],
                desc[p["Designator"]],
            ]
            for p in placement_rows(parts, units="mm" if units == "mm" else "mils")
        ]
        header = [
            "Designator",
            "Footprint",
            f"Center-X({units})",
            f"Center-Y({units})",
            "Layer",
            "Rotation",
            "Comment",
            "Description",
        ]
        return self._output(
            _csv(f"Pick Place for {self._stem}.csv", "pick_place", header, rows)
        )

    def to_micro_step(
        self, output_path: str | Path, options: FabMicroStepOptions | dict | None = None
    ) -> MicroStepStats:
        from ._fab_micro_step import model

        self._check()
        path = Path(output_path)
        require_leaf_filename(path.name)
        text, stats = model(self.view, self._rows(), path.stem, options)
        self._output(FabFile(path.name, text.encode())).write(
            path.parent, overwrite=True
        )
        return stats
