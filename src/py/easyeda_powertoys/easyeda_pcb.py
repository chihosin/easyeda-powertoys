"""Board document and on-demand, source-indexed typed collections."""

# Public type spelling follows the reference inspect.signature contract.
# ruff: noqa: UP006, UP035, UP037, UP045
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any, List, Optional, Self

from .board_artwork import ARTWORK
from .board_edit import BoardMetadata
from .easyeda_design import (
    AmbiguousLookupError,
    DesignDocument,
    EasyEDADesign,
    SourceLocation,
)
from .eprj3 import decode
from .object_collection import EasyEDAObjectCollection
from .pcb_metadata import PROJECTIONS, BoardProperty, grid_origin, pad_clearance
from .pcb_objects import NetRef, NetTable

if TYPE_CHECKING:
    from .pcb_graphics import BoundingBox
from .stackup import MIL, copper_ids

_LAYER_NAMES = {
    1: "F.Cu",
    2: "B.Cu",
    3: "F.SilkS",
    4: "B.SilkS",
    5: "F.Mask",
    6: "B.Mask",
    7: "F.Paste",
    8: "B.Paste",
    9: "F.Fab",
    10: "B.Fab",
    11: "Edge.Cuts",
    12: "*.Cu",
    13: "Dwgs.User",
    14: "Eco1.User",
}
_GRAPHICS = (
    "gr_texts",
    "gr_lines",
    "gr_rects",
    "gr_arcs",
    "gr_circles",
    "gr_polys",
    "gr_curves",
    "gr_ellipses",
    "gr_ellipse_arcs",
    "gr_text_boxes",
)
_ORDER = (
    "layers",
    "nets",
    "net_chains",
    "properties",
    *_GRAPHICS,
    "images",
    *ARTWORK.values(),
    "footprints",
    "zones",
    "dimensions",
    "segments",
    "vias",
    "arcs",
    "groups",
    "embedded_files",
    "unknown_elements",
)


class IncompleteGeometryError(ValueError):
    """One or more requested components have invalid geometry."""

    def __init__(self, failures):
        self.failures = tuple(failures)
        super().__init__(
            "; ".join(
                f"{ref} at {source.path}:{source.line} {reason}"
                for ref, source, reason in failures
            )
        )


@dataclass(frozen=True)
class OutlineCarrier:
    owner_kind: str
    owner_ref: str
    item: object


class _Items:
    def __set_name__(self, owner, name):
        self.name = name

    def __set__(self, obj, value):
        raise AttributeError(f"{self.name} is a read-only board collection")

    def __get__(self, obj, owner):
        if obj is None:
            return self
        return EasyEDAObjectCollection(lambda: obj._group(self.name), owner=obj)


class EasyEDAPcb(BoardMetadata, DesignDocument):
    layers = _Items()
    nets = _Items()
    net_chains = _Items()
    properties = _Items()
    images = _Items()
    barcodes = _Items()
    constraints = _Items()
    tables = _Items()
    stackup_tables = _Items()
    drill_charts = _Items()
    drill_maps = _Items()
    generated_items = _Items()
    dimensions = _Items()
    groups = _Items()
    embedded_files = _Items()
    footprints = _Items()
    segments = _Items()
    vias = _Items()
    arcs = _Items()
    zones = _Items()
    unknown_elements = _Items()
    gr_texts = _Items()
    gr_lines = _Items()
    gr_rects = _Items()
    gr_arcs = _Items()
    gr_circles = _Items()
    gr_polys = _Items()
    gr_curves = _Items()
    gr_ellipses = _Items()
    gr_ellipse_arcs = _Items()
    gr_text_boxes = _Items()

    def __init__(
        self,
        path: Path | str | None = None,
        *,
        board: str | None = None,
        pcb: str | None = None,
        property_scope: str = "native",
    ) -> None:
        if path is None:
            if board is not None or pcb is not None:
                raise ValueError("Board selection requires a project path")
            design = type(self).new().design
        else:
            design = EasyEDADesign.from_file(path, board=board, pcb=pcb)
        if design.pcb is None:
            raise ValueError("No PCB on selected board")
        super().__init__(design, design.pcb._document)
        design._pcb = self
        self._select_properties(property_scope)

    def _select_properties(self, scope):
        if scope not in ("native", "custom"):
            raise ValueError("Expected native or custom property scope")
        self.design._pcb_property_scope = scope

    @classmethod
    def new(cls, *, paper: str = "A4", property_scope: str = "native") -> "EasyEDAPcb":
        """Build an independent, unpublished EPRJ3 board."""
        from .easyeda_project import EasyEDAProject

        result = EasyEDAProject.create("Untitled", None).add_pcb(page_size=paper)
        result._select_properties(property_scope)
        return result

    @classmethod
    def from_file(
        cls,
        path: Path | str,
        *,
        board: str | None = None,
        pcb: str | None = None,
        net_names: str = "native",
        instance_paths: str = "native",
        property_scope: str = "native",
    ) -> "EasyEDAPcb":
        """Select report labels and native or absolute paths for flat placements."""
        if path is None:
            raise TypeError("Expected a project or member path")
        if net_names not in ("native", "kicad"):
            raise ValueError("Expected native or kicad net names")
        if instance_paths not in ("native", "absolute"):
            raise ValueError("Expected native or absolute instance paths")
        result = cls(path, board=board, pcb=pcb, property_scope=property_scope)
        result._absolute_paths = instance_paths == "absolute"
        if net_names == "kicad":
            from .net_labels import reporting_labels

            result._report_names = reporting_labels(result)
        return result

    _absolute_paths = False
    _report_names = None

    def net_name_aliases(self) -> dict[str, str]:
        """Return a detached native-to-display map for automatically named nets."""
        return dict(self._report_names or {})

    def __enter__(self) -> Self:
        """Hold this board's design for a batch iteration."""
        self.design._ensure_open()
        return self

    def __exit__(self, exc_type, exc, tb):
        """Release the whole owning design, including cached drawings and sheets."""
        self.design.close()

    @classmethod
    def _bind(cls, design, document):
        result = cls.__new__(cls)
        DesignDocument.__init__(result, design, document)
        return result

    @cached_property
    def _token(self):
        return object()

    @property
    def project(self):
        return self.design.project

    @property
    def source_sha256(self) -> str:
        """Digest of the exact saved PCB member, distinct from the project version."""
        return self.project.source.files[self._document.atoms[0].path]

    def source_inventory(self, detail: str = "summary") -> dict:
        """Inventory active records of this PCB document, including unknown types."""
        from collections import Counter
        from copy import deepcopy

        if detail not in ("summary", "objects", "debug"):
            raise ValueError(f"Unknown inventory detail {detail}")
        rows = self._document.atoms
        data = {
            "schema": "easyeda.pcb.source_inventory/1",
            "pcb": self.uuid,
            "sha256": self.source_sha256,
            "counts": dict(Counter(a.key[1] for a in rows)),
        }
        if detail != "summary":
            data["objects"] = [
                a.location()
                if detail == "objects"
                else {
                    **a.location(),
                    "header": deepcopy(a.header),
                    "body": deepcopy(a.body),
                }
                for a in rows
            ]
        return data

    def iter_properties(self) -> Iterator[BoardProperty]:
        """Iterate custom fields and, in native scope, PCB META title and description."""
        return iter(self.properties)

    def get_property_object(self, key: str) -> BoardProperty | None:
        return self.properties.first(key=str(key))

    def get_property(self, key: str) -> str | None:
        item = self.get_property_object(key)
        return item.value if item is not None else None

    def get_property_value(self, key: str, default: str = "") -> str:
        value = self.get_property(key)
        return default if value is None else value

    @property
    def embedded_fonts(self) -> bool:
        """Whether a PCB attachment declares a font MIME type. FONT outlines are caches."""
        return any(f.media_type.startswith("font/") for f in self.embedded_files)

    @property
    def pad_to_mask_clearance(self) -> float:
        """Shared front/back default in mm, excluding local pad overrides."""
        return pad_clearance(self._solder_defaults.get("SOLDER"), "SOLDER")

    @property
    def pad_to_paste_clearance(self) -> float:
        """Shared front/back default in mm, excluding local pad overrides."""
        return pad_clearance(self._film_defaults("PASTE").get("PASTE"), "PASTE")

    @property
    def grid_origin_mm(self) -> tuple[float, float] | None:
        """Origin of the Pro document grid in board coordinates, if authored."""
        canvas = self._index["CANVAS"]
        if not canvas:
            return None
        (row,) = canvas
        return grid_origin(row.body)

    @property
    def aux_axis_origin_mm(self) -> tuple[float, float]:
        """Pro uses the canvas origin for standard board output."""
        return self.grid_origin_mm or (0.0, 0.0)

    def bake_virtual_layers(
        self, options: Any = None, *, variant: Optional[str | dict] = None
    ) -> Any:
        """Plan owned Pro assembly POLYs. Write only via Drawing.write_copy()."""
        from .fab.bake import BakeVirtualLayersOptions
        from .fab.virtual import KEYS

        if options is None:
            options = BakeVirtualLayersOptions()
        elif isinstance(options, dict):
            options = BakeVirtualLayersOptions(**options)
        if not isinstance(options, BakeVirtualLayersOptions):
            raise TypeError("Expected BakeVirtualLayersOptions")
        if not options.layers or set(options.layers) - set(KEYS):
            raise ValueError("Unknown or empty virtual layer selection")
        if options.layer_map is not None or options.force or not options.clear_existing:
            raise ValueError("Pro uses owned assembly graphics and fixed layer IDs")
        if isinstance(variant, str):
            variant = self.assembly_plan(variant)
        return self.fabrication().bake(
            options.layers, plan=variant, **(options.virtual_options or {})
        )

    def fab(
        self, *, variant: str | dict | None = None, stem: Optional[str] = None
    ) -> Any:
        """Bind named fabrication outputs to a saved PCB and explicit assembly plan."""
        from .fab.fab import Fab

        return Fab.from_pcb(self, variant=variant, stem=stem)

    def to_svg(
        self,
        layers: Optional[List[str]] = None,
        fill: str = "#000000",
        stroke: str = "#000000",
        black_and_white: bool = True,
        profile: str | None = None,
        options=None,
    ) -> str:
        """Render a saved PCB using canonical PCB layer names or native artwork keys."""
        from .fab import LAYERS

        if profile is not None or options is not None:
            raise ValueError("Use fabrication().svg for EasyEDA view options")
        if fill != stroke:
            raise ValueError("Fabrication layers require a single color per layer")
        fab = self.fabrication()
        aliases = {
            layer.canonical_name: LAYERS.get(n, f"INNER_{n}")
            for n, layer in self._layers.items()
            if n in LAYERS or n in self.copper_layers
        }
        selected = (
            list(fab.view.layers)
            if layers is None
            else [aliases.get(k, k) for k in layers]
        )
        if unknown := set(selected) - fab.view.layers.keys():
            raise ValueError(f"Unknown artwork layers {sorted(unknown)}")
        styles = {k: {"color": fill} for k in selected} if black_and_white else None
        return fab.svg(selected, styles=styles)

    def plane_regions(self):
        """Read authored PLANE contours in native mil, with ARC angles in degrees."""
        from .plane import planes

        if self.needs_repour:
            raise ValueError("Reload the saved candidate after native repour")
        return tuple(
            planes(
                {
                    a.key[1:]: a.body
                    for a in self._document.atoms
                    if a.key[1] in ("LAYER", "LAYER_FILL")
                }
            )
        )

    def fab_view(self, *, diagnostic=False):
        """Return saved layer artwork in document millimeters."""
        return self.fabrication(diagnostic=diagnostic).view

    def fabrication(self, *, diagnostic=False):
        """Bind drawing, Gerber, drills and IPC-2581 to this saved revision."""
        from .fab.board import Fabrication

        return Fabrication(self, diagnostic=diagnostic)

    def export_model(self, kind, *, models=None, variant=None, options=None):
        """Return model bytes and the existing calibration and coverage manifest."""
        from .fab.solid import export_model

        return export_model(self, kind, models=models, variant=variant, options=options)

    def preview(self):
        return self.design.preview()

    def verify_copy(
        self,
        destination,
        *,
        client,
        expected_digest: str,
        allow_primitives=(),
        movable=(),
    ):
        """Repour and check a new candidate directory using two owned Pro sessions.

        The new project is under project/. The receipt binds its closed digest
        to both sessions. Inspect failure.json and reacquire handles from disk
        if verification fails. No session writes to this design's own files.
        """
        from .native import verify_candidate

        return verify_candidate(
            self,
            destination,
            client=client,
            expected_digest=expected_digest,
            allow_primitives=allow_primitives,
            movable=movable,
        )

    def save_copy(self, destination, **options):
        return self.design.save_copy(destination, **options)

    def save(
        self,
        path: Path | str,
        *,
        client=None,
        expected_digest=None,
        allow_properties=(),
    ) -> None:
        """A Pro board is a folder project. Supply a new directory and explicit scope."""
        path = Path(path)
        if path.suffix or path.exists() or client is None or expected_digest is None:
            raise ValueError(
                "Use save_copy with a new directory, client and expected digest"
            )
        self.save_copy(
            path,
            client=client,
            expected_digest=expected_digest,
            allow_properties=allow_properties,
        )

    _geometry = None
    _allowed_nets = None
    _allowed_ids = None

    _movable = frozenset()

    def authorize(self, *, nets, primitives=(), movable=(), fixed=()):
        """Limit geometry edits to named nets and existing native primitive IDs."""
        if self._geometry is not None:
            raise ValueError("Set the scope before editing")
        if any(isinstance(x, str) for x in (nets, primitives, movable, fixed)):
            raise TypeError("Use collections for nets and primitives")
        names, ids = frozenset(nets), frozenset(primitives)
        if not names <= self._nets.keys() or "" in names:
            raise ValueError("Unknown net selection")
        if ids - {
            a.key[2]
            for k in ("LINE", "ARC", "VIA", "POUR", "REGION", "ATTR", "STRING")
            for a in self._index[k]
        }:
            raise ValueError("Unknown primitive selection")
        scope, protected = frozenset(movable), frozenset(fixed)
        if scope or protected:
            refs = {
                a.body["value"]
                for a in self._index["ATTR"]
                if a.body["key"] == "Designator"
            }
            if (scope | protected) - refs:
                raise ValueError("Unknown reference selection")
        self._movable = scope - protected
        self._allowed_nets, self._allowed_ids = names, ids

    def pose_for_pad(self, ref, pin, target, angle):
        """Return the mm pose aligning an unambiguous pad with target."""
        return self._editable_geometry().pose_for_pad(ref, pin, target, angle)

    def _set_pose_field(self, fp, key, value):
        ref = fp.get_property_value("Reference")
        if key == "layer":
            if value not in ("F.Cu", "B.Cu"):
                raise ValueError("Invalid placement layer")
            if value != fp.layer:
                self.flip(ref)
        else:
            self.relocate(
                ref,
                tuple(
                    value if k == key else getattr(fp, k)
                    for k in ("at_x", "at_y", "at_angle")
                ),
            )

    def rotate(self, ref, delta):
        """Rotate by delta degrees CCW around the footprint origin."""
        fp = self._placement(ref)
        self.relocate(ref, (fp.at_x, fp.at_y, fp.at_angle + delta))

    def _placement(self, ref):
        self.design._ensure_open()
        if ref not in self._movable:
            raise ValueError(f"Move outside allowlist: {ref}")
        (fp,) = [f for f in self.footprints if f.get_property_value("Reference") == ref]
        return fp

    def relocate(self, ref, pose):
        """Set absolute x, y (mm) and rotation (degrees CCW) after disconnecting."""
        self._transform(ref, pose, False)

    def flip(self, ref):
        """Reflect a detached footprint about its local X axis."""
        self._transform(ref, None, True)

    def _transform(self, ref, pose, flip):
        fp = self._placement(ref)
        model = self._editable_geometry()
        owner, body, _ = model.parts[ref]
        attrs = model.attrs[owner]
        layers = {body["layerId"]}
        for attr in attrs.values():
            if attr.get("valueVisible") or attr.get("keyVisible"):
                if attr.get("locked"):
                    raise ValueError(f"Locked visible property of {ref}")
                layers.add(attr.get("layerId"))
        if flip:
            layers.update((1, 2, 3, 4))
        if layers & self._locked_layers:
            raise ValueError("Locked placement layer")
        if self._index["POUR"]:
            _ = self._zones
        # Retain only the mutable rows touched by this transform. A failed
        # projection must not undo earlier successful route edits.
        previous = [(r, r.copy()) for r in (body, *attrs.values())]
        saved_doc = (
            model.doc[:] if not model.needs_repour and self._index["POUR"] else None
        )
        scope = model.authorized.copy()
        try:
            if flip:
                model.flip(ref, movable=self._movable)
            else:
                model.relocate(ref, pose, movable=self._movable)
            model.authorized.add(("COMPONENT", owner))
            fp._sync_pose(body, attrs)
        except Exception:
            for row, old in previous:
                row.clear()
                row.update(old)
            if saved_doc is not None:
                model.doc[:] = saved_doc
                model.needs_repour = False
            model.authorized = scope
            raise
        self.__dict__.pop("_pins_at", None)
        self._changed(model)

    def embed_typeface(self, font_path, *, primitive_ids):
        """Cache local TrueType outlines for named silk STRINGs in a clean candidate.

        Approve the returned FONT identities and STRING edits separately on save.
        Position, alignment, angle and mirror remain native STRING attributes.
        """
        from .fab.typeface import text_cache

        self.design._ensure_open()
        ids = set(primitive_ids)
        if not ids or not self._allowed_ids or ids - self._allowed_ids:
            raise ValueError("Unauthorized silkscreen")
        if self._geometry is not None:
            raise ValueError("Embed the font in a separate clean candidate")
        stream = self.design.project.source.streams[self._document.atoms[0].path]
        if any(
            a[0].body["docType"] == "FONT" or uid == "FONT"
            for uid, a in stream.active.items()
        ):
            raise ValueError("Existing project font cache")
        labels = {a.key[2]: a.body for a in self._index["STRING"] if a.key[2] in ids}
        if labels.keys() != ids or any(
            r.get("locked")
            or r["layerId"] not in (3, 4)
            or r["layerId"] in self._locked_layers
            or any(
                r.get(k) for k in ("italic", "bold", "reverse", "expansion", "parentId")
            )
            for r in labels.values()
        ):
            raise ValueError("Expected unlocked plain silk strings")
        cache = {}
        names = {}
        for uid, r in labels.items():
            key, body = text_cache(font_path, r["text"], r["fontSize"])
            names[uid] = decode(key)[1]
            if names[uid] == r.get("fontFamily") or cache.setdefault(key, body) != body:
                raise ValueError("Conflicting font cache")
        if any(
            a.key[2] not in ids and a.body.get("fontFamily") in names.values()
            for a in stream.atoms
            if a.body
        ):
            raise ValueError("Face in use by other records")
        try:
            for uid, name in names.items():
                self.silkscreen(uid, font_family=name)
        except Exception:
            self.discard_geometry()
            raise
        self._geometry.font_cache = cache
        return tuple(("FONT", k) for k in cache)

    def silkscreen(
        self,
        primitive_id,
        position=None,
        *,
        angle=None,
        height=None,
        stroke=None,
        font_family=None,
        bold=None,
        mirror=None,
    ):
        """Edit one explicitly selected native label. Omitted fields are preserved."""
        from .pcb_graphics import graphics

        if not self._allowed_ids or primitive_id not in self._allowed_ids:
            raise ValueError("Unauthorized silkscreen")
        model = self._editable_geometry()
        (atom,) = [
            a
            for k in ("STRING", "ATTR")
            for a in self._index[k]
            if a.key[2] == primitive_id
        ]
        layer = atom.body["layerId"]
        if layer in self._locked_layers:
            raise ValueError("Locked silkscreen layer")
        owner = atom.body.get("parentId")
        if atom.key[1] == "ATTR":
            ref = model.attrs[owner]["Designator"]["value"]
            fp = self._placement(ref)
            row = model.attrs[owner][atom.body["key"]]
        else:
            (label,) = [t for t in self.gr_texts if t.uuid == primitive_id]
            row = next(
                r
                for h, r in model.doc
                if h["type"] == "STRING" and h.get("id") == primitive_id
            )
        old = row.copy()
        scope = model.authorized.copy()
        try:
            model.silkscreen(
                primitive_id,
                position,
                angle=angle,
                height=height,
                stroke=stroke,
                font_family=font_family,
                bold=bold,
                mirror=mirror,
            )
            if atom.key[1] == "ATTR":
                fp._sync_pose(model.parts[ref][1], model.attrs[owner])
            else:
                (updated,) = graphics(
                    replace(atom, body=row), self.layer_name(layer), self._source(atom)
                )
                vars(label).update(vars(updated))
        except Exception:
            row.clear()
            row.update(old)
            model.authorized = scope
            raise
        self._changed(model)

    def trace(self, net, layer, width, points):
        """Add a connected chain from mm points and ref.pin anchors, atomically."""
        from itertools import pairwise

        from .pcb_objects import Segment

        model = self._editable_geometry()
        if (
            net not in self._nets
            or not net
            or (self._allowed_nets is not None and net not in self._allowed_nets)
        ):
            raise ValueError(f"Net outside edit scope {net}")
        layer_id = self._copper_id(layer)
        resolved = model.resolve_trace(net, layer_id, width, points)
        segments = [
            Segment(*p, *q, width, layer, self._ref(net)) for p, q in pairwise(resolved)
        ]
        for segment in segments:
            self._check_endpoints(segment, net)
        if self._index["POUR"]:
            _ = self._zones
        items = self._group("segments")
        ids = model.trace(net, layer_id, width, resolved)
        for segment, uid in zip(segments, ids, strict=True):
            self._attach(segment, uid, items, net)
        self._changed(model)
        return segments

    @property
    def needs_repour(self) -> bool:
        return self._geometry is not None and self._geometry.needs_repour

    def _editable_geometry(self):
        from .design import Design

        self.design._ensure_open()
        if self.design._edits or self.design._board_patch is not None:
            raise ValueError(
                "Use a separate candidate for geometry and attribute edits"
            )
        if self._geometry is not None:
            if getattr(self._geometry, "font_cache", None):
                raise ValueError("Discard the font candidate before editing")
            return self._geometry
        if "_prepared" in self.__dict__:
            return self._prepared
        stream = self.design.project.source.streams[self._document.atoms[0].path]
        result = Design._from_stream(stream)
        if result.doc[0][1]["uuid"] != self.uuid:
            raise ValueError("Wrong PCB for geometry edit")
        result.net_names.update(set(self._nets) - {""})
        self._prepared = result
        return result

    def _changed(self, geometry):
        self._geometry = geometry
        self.__dict__.pop("_by_source", None)
        if geometry.needs_repour:
            for z in self._zones:
                if z.keepout is None:
                    z._saved_fill = None
                    z.filled_polygons = []
                    z.native_contours = []
                    z.fill_strokes = []
                    z.fill_enabled = False
                    z.fill_state = "stale"

    @cached_property
    def _locked_layers(self):
        return {
            decode(row.key[2])[1]
            for row in self._index["LAYER"]
            if row.body.get("locked")
        }

    def _copper_id(self, layer: str) -> int:
        for key in self.copper_layers:
            if self.layer_name(key) == layer:
                if key in self._locked_layers:
                    raise ValueError(f"Locked layer {layer}")
                return key
        raise ValueError(f"Unknown copper layer {layer}")

    def _check_endpoints(self, obj, name):
        from .pcb_objects import Arc, Segment

        if not isinstance(obj, (Segment, Arc)):
            return
        layer = self._copper_id(obj.layer)
        for x, y in ((obj.start_x, obj.start_y), (obj.end_x, obj.end_y)):
            for net, layers, ref, number in self._pins_at.get(
                (round(x, 6), round(y, 6)), ()
            ):
                if net != name or layer not in layers:
                    raise ValueError(f"Wrong net or layer at {ref}.{number}")

    @cached_property
    def _pins_at(self):
        # Route endpoints only need placed centers, net identities and copper
        # spans. Use the current candidate, not saved poses or mutable handles.
        from .design import records
        from .fab.paths import PlacedPad, Pose

        model = self._editable_geometry()
        pins = defaultdict(list)
        for ref, (owner, body, lib) in model.parts.items():
            pose = Pose(*model.pose(ref), body["layerId"] == 2)
            for header, row in records(lib, "PAD"):
                local = header["id"]
                net = model.nets[owner, row["num"], local]
                pad = PlacedPad(
                    ref, local, net, row, pose, model.layers, self._solder_defaults
                )
                pins[tuple(round(v, 6) for v in pad.center)].append(
                    (net, pad.layers, ref, pad.pin)
                )
        return pins

    @staticmethod
    def _binding(obj):
        from .pcb_objects import Arc, Segment, Via, Zone

        return {
            Segment: ("LINE", "segments"),
            Arc: ("ARC", "arcs"),
            Via: ("VIA", "vias"),
            Zone: ("REGION" if getattr(obj, "keepout", None) else "POUR", "zones"),
        }.get(type(obj))

    def add_object(self, obj: object) -> object:
        """Append one independent route or zone. Native IDs are assigned once."""

        from .pcb_objects import append_primitive

        self.design._ensure_open()
        if type(obj) in ARTWORK:
            return self._edit_artwork(obj, remove=False)
        binding = self._binding(obj)
        if binding is None:
            raise TypeError(f"unsupported PCB object type: {type(obj).__name__}")
        if obj.source is not None or obj._owner is not None:
            raise ValueError("Object already belongs to a board")
        kind, group = binding
        name = self.net_table().name_of(obj.net)
        if kind != "REGION":
            if not name or name not in self._nets:
                raise ValueError(f"Unknown net {name!r}")
            if (
                obj.net.ordinal is not None
                and self._nets[name].ordinal != obj.net.ordinal
            ):
                raise ValueError("Conflicting net name and ordinal")
            if self._allowed_nets is not None and name not in self._allowed_nets:
                raise ValueError(f"Net outside edit scope {name}")
        if kind == "VIA" and self._locked_layers.intersection(self.copper_layers):
            raise ValueError("Locked layer in via span")
        self._check_endpoints(obj, name)
        geometry = self._editable_geometry()
        items = self._group(group)
        if geometry.needs_repour or self._index["POUR"]:
            _ = self._zones
        uid = append_primitive(geometry, obj, net=name, layer_id=self._copper_id)
        self._attach(obj, uid, items, name)
        self._changed(geometry)
        return obj

    def _attach(self, obj, uid, items, name):
        from copy import deepcopy

        from .pcb_objects import Via

        if isinstance(obj, Via) and not obj.layers:
            obj.layers = ["F.Cu", "B.Cu"]
        obj.uuid = uid
        obj._owner = self._token
        obj.net = self._ref(name)
        obj.source = replace(self.source, line=0, record_id=uid)
        items.append(obj)
        self.__dict__.setdefault("_inserted", {})[uid] = (obj, deepcopy(obj))

    def remove_object(self, obj: object) -> bool:
        """Remove the exact owned object. A sibling candidate never shares handles."""
        self.design._ensure_open()
        if type(obj) in ARTWORK:
            return self._edit_artwork(obj, remove=True)
        binding = self._binding(obj)
        if binding is None:
            return False
        kind, group = binding
        items = self._group(group)
        index = next((i for i, x in enumerate(items) if x is obj), None)
        if index is None:
            return False
        uid = obj.uuid
        if obj.source is None or obj.source.record_id != uid:
            raise ValueError("Changed primitive identity")
        inserted = self.__dict__.get("_inserted", {})
        if uid not in inserted and (
            self._allowed_ids is None or uid not in self._allowed_ids
        ):
            raise ValueError(f"Unauthorized primitive {uid}")
        if kind == "VIA" and self._locked_layers.intersection(self.copper_layers):
            raise ValueError("Locked layer in via span")
        if any(
            a.key[2] == uid and a.body.get("layerId") in self._locked_layers
            for a in self._index[kind]
        ):
            raise ValueError(f"Locked layer for {uid}")
        geometry = self._editable_geometry()
        allowed = (
            geometry.net_names if self._allowed_nets is None else self._allowed_nets
        )
        if self._index["POUR"]:
            _ = self._zones
        if group == "zones":
            geometry.remove_areas({uid}, allowed_nets=allowed, allowed_keepouts={uid})
        else:
            geometry.remove_routes({uid}, allowed_nets=allowed)
        del items[index]
        inserted.pop(uid, None)
        self._changed(geometry)
        if not inserted and not any(
            (k, a.key[2]) in geometry.authorized
            for k in (
                "LINE",
                "VIA",
                "ARC",
                "REGION",
                "POUR",
                "COMPONENT",
                "ATTR",
                "STRING",
            )
            for a in self._index[k]
        ):
            self.discard_geometry()
        return True

    def discard_geometry(self) -> None:
        """Restore the saved primitives and fills. Reacquire handles after reset."""
        if self._geometry is not None:
            for fp in self.__dict__.get("_footprints", ()):
                if ("COMPONENT", fp.uuid) in self._geometry.authorized or any(
                    ("ATTR", a.key[2]) in self._geometry.authorized
                    for a in self._footprint_attrs[fp.uuid].values()
                ):
                    fp._sync_pose(
                        fp._atom.body,
                        {k: a.body for k, a in self._footprint_attrs[fp.uuid].items()},
                    )
        for key in (
            "_pins_at",
            "_graphics",
            "_geometry",
            "_prepared",
            "_routes",
            "_zones",
            "_by_source",
            "_inserted",
        ):
            self.__dict__.pop(key, None)

    def _check_insertions(self):
        if any(
            obj != before for obj, before in self.__dict__.get("_inserted", {}).values()
        ):
            raise ValueError("A bound primitive was modified outside its transaction")

    def _source(self, a):
        return replace(self.source, line=a.line, record_id=a.key[2])

    @cached_property
    def _index(self):
        if self.design.project.source.duplicates:
            raise ValueError("Duplicate source record")
        by_kind = defaultdict(list)
        for a in self._document.atoms:
            by_kind[a.key[1]].append(a)
        return by_kind

    @cached_property
    def copper_layers(self):
        return copper_ids(
            [
                (a.header, a.body)
                for k in ("LAYER", "LAYER_PHYS")
                for a in self._index[k]
            ]
        )

    @cached_property
    def stackup(self):
        from .stackup import Stackup

        return Stackup.read([(a.header, a.body) for a in self._document.atoms])

    @property
    def thickness(self) -> float:
        """Finished copper and dielectric stack in mm, excluding coatings."""
        return sum(self.stackup.copper_mm) + sum(self.stackup.dielectric_mm)

    @cached_property
    def _layers(self):
        from .pcb_objects import Layer, LayerType

        ids = self.copper_layers
        names = dict(_LAYER_NAMES)
        names.update({i: f"In{n}.Cu" for n, i in enumerate(ids[1:-1], 1)})
        layers = {}
        for a in self._index["LAYER"]:
            i = decode(a.key[2])[1]
            b = a.body
            if not b.get("use") and i not in ids:
                continue
            kind = LayerType.USER
            if i in ids:
                kind = (
                    LayerType.POWER if b["layerType"] == "PLANE" else LayerType.SIGNAL
                )
            layers[i] = Layer(
                i,
                names.get(i, f"EasyEDA.{i}"),
                kind,
                b.get("layerName"),
                not b.get("show", True),
                source=self._source(a),
            )
        for i in ids:
            if i not in layers:
                layers[i] = Layer(i, names[i], LayerType.SIGNAL)
        return {i: layers[i] for i in (*ids, *layers)}

    def layer_name(self, layer_id: int) -> str:
        if type(layer_id) is not int:
            raise ValueError(f"Unknown layer {layer_id}")
        if layer_id in self._layers:
            return self._layers[layer_id].canonical_name
        if layer_id in _LAYER_NAMES and layer_id not in (1, 2):
            return _LAYER_NAMES[layer_id]
        raise ValueError(f"Unknown layer {layer_id}")

    @cached_property
    def _nets(self):
        from .pcb_objects import Net

        rows = {}
        for a in self._index["NET"]:
            kind, name = decode(a.key[2])
            if kind != "NET" or not isinstance(name, str) or name in rows:
                raise ValueError(f"Invalid or duplicate net {a.location()}")
            rows[name] = Net(
                len(rows) + 1 if name else None, name, source=self._source(a)
            )
        return rows

    def net_name_by_ordinal(self) -> dict[int, str]:
        return {n.ordinal: n.name for n in self.nets if n.ordinal is not None}

    def net_table(self) -> NetTable:

        return NetTable(self.net_name_by_ordinal())._bound(self._token)

    def resolve_net_ref(self, net_ref: NetRef | None) -> NetRef:
        return self.net_table().resolve(net_ref)

    def resolve_net_name(self, net_ref: NetRef | None) -> str:
        name = self.net_table().name_of(net_ref)
        return self._report_names.get(name, name) if self._report_names else name

    def _ref(self, name):

        return NetRef(name=name or "")._bound(self._token)

    @cached_property
    def _routes(self):
        from .pcb_graphics import arc_midpoint
        from .pcb_objects import Arc, Segment, Via

        routes = {"segments": [], "arcs": [], "vias": []}
        for k in ("LINE", "ARC", "VIA"):
            for a in self._index[k]:
                b = a.body
                common = {
                    "net": self._ref(b.get("netName")),
                    "uuid": a.key[2],
                    "locked": b.get("locked", False),
                    "source": self._source(a),
                }
                if k == "VIA":
                    if b.get("viaType") != "NORMAL":
                        raise ValueError(f"Unsupported via span {a.location()}")
                    routes["vias"].append(
                        Via(
                            b["centerX"] * MIL,
                            -b["centerY"] * MIL,
                            b["viaDiameter"] * MIL,
                            b["holeDiameter"] * MIL,
                            ["F.Cu", "B.Cu"],
                            **common,
                        )
                    )
                    continue
                layer = self.layer_name(b["layerId"])
                if b["layerId"] not in self.copper_layers:
                    continue
                start = (b["startX"] * MIL, -b["startY"] * MIL)
                end = (b["endX"] * MIL, -b["endY"] * MIL)
                if k == "ARC":
                    mid = arc_midpoint(start, end, b["angle"])
                    routes["arcs"].append(
                        Arc(*start, *mid, *end, b["width"] * MIL, layer, **common)
                    )
                else:
                    routes["segments"].append(
                        Segment(*start, *end, b["width"] * MIL, layer, **common)
                    )
        return routes

    @cached_property
    def _graphics(self):
        from .pcb_graphics import UNSUPPORTED_GRAPHICS, graphics

        groups = defaultdict(list)
        for a in self._document.atoms:
            kind = a.key[1]
            if kind in UNSUPPORTED_GRAPHICS:
                raise ValueError(
                    f"Unsupported native graphic {kind} at {self._source(a)}"
                )
            if kind not in ("POLY", "FILL", "STRING", "LINE", "ARC"):
                continue
            i = a.body["layerId"]
            if kind in ("LINE", "ARC") and i in self.copper_layers:
                continue
            for item in graphics(a, self.layer_name(i), self._source(a)):
                groups["gr_" + type(item).__name__[2:].lower() + "s"].append(item)
        return groups

    @cached_property
    def _footprint_attrs(self):
        attrs = defaultdict(dict)
        for a in self._index["ATTR"]:
            b = a.body
            if parent := b.get("parentId"):
                if b["key"] in attrs[parent]:
                    raise ValueError(f"Ambiguous property {a.location()}")
                attrs[parent][b["key"]] = a
        return attrs

    @cached_property
    def _footprints(self):
        from .footprint import bind_footprint

        return [
            bind_footprint(
                self,
                a,
                {
                    k: v.body.get("value")
                    for k, v in self._footprint_attrs[a.key[2]].items()
                },
            )
            for a in self._index["COMPONENT"]
        ]

    @cached_property
    def _pad_nets(self):
        result = {}
        for a in self._index["PAD_NET"]:
            kind, owner, pin, local = decode(a.key[2])
            key = (owner, pin, local)
            if kind != "PAD_NET" or key in result:
                raise ValueError(f"Ambiguous pad net {a.location()}")
            result[key] = a.body["padNet"]
        return result

    @cached_property
    def _solder_defaults(self):
        return self._film_defaults("SOLDER")

    def _film_defaults(self, film):
        defaults = {}
        for row in self._index["RULE"]:
            if row.body.get("ruleState") != "DEFAULT":
                continue
            key = decode(row.key[2])
            if not isinstance(key, list) or len(key) != 3 or key[0] != "RULE":
                raise ValueError(f"Malformed rule ID at {row.location()}")
            if key[1] != film:
                continue
            if film in defaults:
                raise ValueError(f"Ambiguous {film} expansion")
            if not isinstance(row.body.get("ruleContext"), dict) or not key[2]:
                raise ValueError(f"Invalid default {film} rule")
            defaults[film] = row.body["ruleContext"]
        return defaults

    def _pads_for(self, fp):
        from .fab.paths import PlacedPad, Pose
        from .pad import bind_pad

        if fp.layer not in ("F.Cu", "B.Cu"):
            raise ValueError(f"Invalid placement layer {fp.layer}")
        lib = self.design.project.source.documents.get(fp.library_link)
        if not lib or lib[0].kind != "FOOTPRINT":
            raise ValueError(f"Unknown footprint {fp.library_link}")
        ref = fp.get_property_value("Reference")
        pose = Pose(fp.at_x, fp.at_y, fp.at_angle, fp.layer == "B.Cu")
        pads = []
        for a in lib[0].of("PAD"):
            key = (fp.uuid, a.body["num"], a.key[2])
            if key not in self._pad_nets:
                raise ValueError(f"Missing PAD_NET for {key}")
            physical = PlacedPad(
                ref,
                a.key[2],
                self._pad_nets[key],
                a.body,
                pose,
                self.copper_layers,
                self._solder_defaults,
            )
            pads.append(bind_pad(self, fp, a, physical))
        return pads

    @cached_property
    def standalone_pads(self):
        """Pads owned by the board itself, including stand-alone mechanical holes."""
        from .fab.paths import PlacedPad, Pose
        from .pad import bind_pad

        return tuple(
            bind_pad(
                self,
                None,
                a,
                PlacedPad(
                    "",
                    a.key[2],
                    a.body.get("netName", ""),
                    a.body,
                    Pose(),
                    self.copper_layers,
                    self._solder_defaults,
                ),
            )
            for a in self._index["PAD"]
        )

    def pads(self, only_ref=None):
        """Collect component pads, with failure locations for an incomplete board."""
        failures = []
        result = []
        for fp in self.footprints:
            ref = fp.get_property_value("Reference")
            if only_ref is not None and ref != only_ref:
                continue
            try:
                result.extend(fp.pads)
            except (KeyError, ValueError, TypeError) as exc:
                failures.append((ref, fp.source, str(exc)))
        if only_ref is None and not failures and len(result) != len(self._pad_nets):
            failures.append(("", self.source, "Pad map incomplete"))
        if failures:
            raise IncompleteGeometryError(failures)
        return result

    def pad(self, ref: str, pin: str, *, local_id: str | None = None):
        """Select a physical pad by number and optionally its local record ID."""
        matches = [
            p
            for p in self.pads(ref)
            if p.number == pin and (local_id is None or p.local_id == local_id)
        ]
        if len(matches) > 1:
            raise AmbiguousLookupError(
                f"Multiple pads for {ref}.{pin}", [p.source for p in matches]
            )
        if not matches:
            raise ValueError(f"Unknown pad {ref}.{pin}")
        return matches[0]

    def footprint_outline_items(
        self, layer_name: str = "Edge.Cuts"
    ) -> List[OutlineCarrier]:
        return [
            OutlineCarrier("footprint", fp.uuid, item)
            for fp in self.footprints
            for item in fp.outline_items(layer_name=layer_name)
        ]

    def board_outline_carriers(
        self,
        *,
        include_top_level: bool = True,
        include_footprint_local: bool = True,
        layer_name: str = "Edge.Cuts",
    ) -> List[OutlineCarrier]:
        result = []
        if include_top_level:
            result.extend(
                OutlineCarrier("board", f"board:{i}", item)
                for i, item in enumerate(self.top_level_outline_items(layer_name))
            )
        if include_footprint_local:
            result.extend(self.footprint_outline_items(layer_name))
        return result

    @cached_property
    def _zones(self):
        from .fab.paths import native_path
        from .pcb_objects import FilledPolygon, Keepout, Zone, ZonePolygon

        pours = {
            decode(a.key[2])[1]: a.body.get("pourFill", [])
            for a in self._index["POURED"]
        }
        result = []
        for a in self._document.atoms:
            _, kind, uid = a.key
            if kind not in ("REGION", "POUR"):
                continue
            b = a.body
            layer = self.layer_name(b["layerId"])
            rules = tuple(b.get("prohibitType", []))
            keep = None
            if kind == "REGION":
                if b.get("regionType") != "PROHIBIT" or not rules:
                    raise ValueError(f"Unsupported region {a.location()}")

                def policy(key, rules=rules):
                    return "not_allowed" if key in rules else "allowed"

                keep = Keepout(
                    policy("TRACK"),
                    policy("VIA"),
                    policy("PAD"),
                    policy("COPPER"),
                    policy("COMPONENT"),
                )
            polygons = []
            for raw in b["path"]:
                vertices = native_path(raw)
                polygons.append(
                    ZonePolygon(
                        [v[:2] for v in vertices],
                        pts_segments=[list(v) for v in vertices],
                    )
                )
            filled = []
            strokes = []
            for fill in pours.get(uid, []):
                if fill["fill"] is False and fill["strokeWidth"] > 0:
                    strokes.extend(
                        (fill["strokeWidth"] * 10 * MIL, native_path(raw, scale=10))
                        for raw in fill["path"]
                    )
                    continue
                if not fill["fill"] or fill["strokeWidth"]:
                    raise ValueError(f"Unsupported stroked fill {uid}")
                for raw in fill["path"]:
                    vertices = native_path(raw, scale=10)
                    filled.append(
                        FilledPolygon(
                            layer,
                            points=[v[:2] for v in vertices],
                            pts_segments=[list(v) for v in vertices],
                        )
                    )
            result.append(
                Zone(
                    net=self._ref(b.get("netName")),
                    layers=[layer],
                    layers_plural=layer == "*.Cu",
                    uuid=uid,
                    locked=b.get("locked", False),
                    name=b.get("name"),
                    priority=b.get("order", 0),
                    min_thickness=(b.get("pourType") or {}).get("fineness", 0.25 / MIL)
                    * MIL,
                    keepout=keep,
                    prohibited=rules,
                    polygons=polygons,
                    native_contours=filled,
                    fill_strokes=strokes,
                    fill_enabled=bool(filled or strokes),
                    fill_state="saved" if filled or strokes else "absent",
                    source=self._source(a),
                )
            )
            if filled:
                spec = b.get("pourType") or {}
                result[-1]._bind_fill(pours[uid], spec.get("fineness", 0))
        return result

    @cached_property
    def _unknown(self):
        known = {
            "LINE",
            "ARC",
            "VIA",
            "LAYER",
            "NET",
            "REGION",
            "POUR",
            "POURED",
            "COMPONENT",
            "POLY",
            "STRING",
            "FILL",
            "ATTR",
            "DOCHEAD",
            "META",
            "GROUP",
            "IMAGE",
            "DIMENSION",
            "X_NET",
            "OBJ",
        }
        return [a for a in self._document.atoms if a.key[1] not in known]

    @cached_property
    def _metadata(self):
        return {}

    def _group(self, name):
        if name in ARTWORK.values():
            return self._artwork(name)
        if name in PROJECTIONS:
            if name not in self._metadata:
                self._metadata[name] = tuple(PROJECTIONS[name](self))
            return self._metadata[name]
        if name == "layers":
            return self._layers.values()
        if name == "nets":
            return self._nets.values()
        if name == "footprints":
            return self._footprints
        if name == "zones":
            return self._zones
        if name == "unknown_elements":
            return self._unknown
        if name in _GRAPHICS:
            return self._graphics[name]
        return self._routes[name]

    def iter_objects(self) -> Iterator[object]:
        for name in _ORDER:
            yield from self._group(name)

    @property
    def objects(self) -> "EasyEDAObjectCollection":
        return EasyEDAObjectCollection(self.iter_objects, owner=self)

    @cached_property
    def _by_source(self):
        return {
            item.source: item
            for item in self.iter_objects()
            if getattr(item, "source", None) is not None
        }

    def by_source(self, source: SourceLocation):
        if source.instance_path:
            return next(
                (
                    p
                    for fp in self.footprints
                    if fp.uuid == source.instance_path
                    for p in fp.pads
                    if p.source == source
                ),
                None,
            )
        if source.record_id in {a.key[2] for a in self._index["PAD"]}:
            return next((p for p in self.standalone_pads if p.source == source), None)
        return self._by_source.get(source)

    def top_level_outline_items(self, layer_name: str = "Edge.Cuts") -> List[object]:
        return [
            x
            for key in (
                "gr_lines",
                "gr_arcs",
                "gr_rects",
                "gr_circles",
                "gr_polys",
                "gr_curves",
                "gr_ellipses",
                "gr_ellipse_arcs",
            )
            for x in self._group(key)
            if x.layer == layer_name
        ]

    def get_bounds(self, layers: Optional[List[str]] = None) -> "BoundingBox":
        """Drawing bounds. Footprint extents are included even with a layer filter."""
        return self._bounds(layers, physical=False)

    def physical_bounds(self, layers: Optional[List[str]] = None) -> "BoundingBox":
        """Use analytic routing arc envelopes with round caps for physical extents."""
        return self._bounds(layers, physical=True)

    def _bounds(self, layers, *, physical):
        from .pcb_graphics import BoundingBox

        result = BoundingBox()
        for pad in self.standalone_pads:
            if layers is None or any(
                layer in pad.layers
                or (layer in ("F.Mask", "B.Mask") and "*.Mask" in pad.layers)
                or any(layer == self.layer_name(i) for i in pad.layer_ids)
                for layer in layers
            ):
                result.merge(pad.board_bounds)
        for key in ("footprints", "segments", "vias", "arcs", "zones", *_GRAPHICS):
            for x in self._group(key):
                if (
                    layers is None
                    or key == "footprints"
                    or (
                        any(s in x.layers for s in layers)
                        if key == "vias"
                        else x.layer in layers
                    )
                ):
                    result.merge(
                        x.physical_bounds()
                        if physical and key == "arcs"
                        else x.get_bounds()
                    )
        return result
