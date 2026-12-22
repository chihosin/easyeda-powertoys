"""Logical connectivity of one EasyEDA Pro design.

Public data classes adapted from kicad_monkey/kicad_netlist_model.py at
c85d679c8de4bbba2abe9d966185f7d45cc93556, copyright 2026 Wavenumber LLC,
MIT license (see LICENSE). Source addresses are native EasyEDA occurrences.
"""

# Preserve the upstream spelling of public signatures for inspect.signature.
# ruff: noqa: UP006, UP035, UP045
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Dict, List, Optional

from .easyeda_design import AmbiguousLookupError, EasyEDADesign, SourceLocation
from .easyeda_schematic import (
    EasyEDASchematicInstance,
    component_fields,
    component_flag,
)
from .schematic import Schematic, SymbolKind, attributes, value
from .schematic_graph import UnsupportedBusError, _component_identity

if TYPE_CHECKING:
    from .easyeda_pcb import EasyEDAPcb
    from .easyeda_schematic import EasyEDASchematic
    from .footprint import Footprint
    from .pad import Pad
    from .pcb_objects import Arc, Segment, Via


class NetlistError(ValueError):
    """Compilation failed because saved connectivity could not be resolved."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class NetlistDiagnostic:
    code: str
    source: SourceLocation


@dataclass
class EasyEDANetlistTerminal:
    """A terminal on a logical net. The sheet path identifies the occurrence."""

    designator: str
    pin: str
    pin_name: str = ""
    pin_type: str = ""
    sheet_path: str = ""
    source_pin_id: str = ""
    svg_id: str = ""
    source_symbol_id: str = ""

    source: SourceLocation | None = field(default=None, init=False)
    nc: bool = field(default=False, init=False)
    component_id: str = field(default="", init=False)

    def __post_init__(self) -> None:
        self.designator = str(self.designator)
        self.pin = str(self.pin)
        self.source_pin_id = str(self.source_pin_id or "")
        self.source_symbol_id = str(self.source_symbol_id or "")
        self.svg_id = str(self.svg_id or "")


@dataclass
class EasyEDANetEndpoint:
    """An object involved in schematic net tracing."""

    endpoint_id: str
    role: str
    element_id: str = ""
    object_id: str = ""
    name: str = ""
    source_sheet: str = ""
    connection_point: Optional[tuple[int, int]] = None

    def __post_init__(self) -> None:
        self.endpoint_id = str(self.endpoint_id or "")
        self.role = str(self.role or "")
        self.element_id = str(self.element_id or "")
        self.object_id = str(self.object_id or "")
        self.name = str(self.name or "")
        self.source_sheet = str(self.source_sheet or "")


@dataclass
class EasyEDANet:
    """Logical connectivity group with a local, sequential code."""

    name: str
    code: int = 0
    terminals: List[EasyEDANetlistTerminal] = field(default_factory=list)
    driver_priority: int = 0
    driver_kind: str = ""
    auto_named: bool = False
    aliases: List[str] = field(default_factory=list)
    graphical: Dict[str, List[str]] = field(default_factory=dict)
    is_bus: bool = False
    net_class: str = ""
    endpoints: List[EasyEDANetEndpoint] = field(default_factory=list)

    def add_terminal(self, terminal: EasyEDANetlistTerminal) -> None:
        self.terminals.append(terminal)

    def add_endpoint(self, endpoint: EasyEDANetEndpoint) -> None:
        self.endpoints.append(endpoint)


@dataclass
class EasyEDANetlistComponentUnit:
    """Pin numbers for one placed unit."""

    name: str
    pins: list[str] = field(default_factory=list)


@dataclass
class EasyEDANetlistComponent:
    """A logical component may contain several placed units."""

    reference: str
    value: str = ""
    footprint: str = ""
    datasheet: str = ""
    description: str = ""
    fields: Dict[str, str] = field(default_factory=dict)
    libsource_lib: str = ""
    libsource_part: str = ""
    libsource_description: str = ""
    sheet_path_names: str = ""
    sheet_path_uuids: str = ""
    instance_uuid: str = ""
    instance_uuids: List[str] = field(default_factory=list)
    properties: Dict[str, str] = field(default_factory=dict)
    units: List[EasyEDANetlistComponentUnit] = field(default_factory=list)
    in_bom: bool = True
    on_board: bool = True
    dnp: bool = False
    source_occurrences: List[tuple[str, str]] = field(default_factory=list)
    sources: List[SourceLocation] = field(default_factory=list, init=False)


@dataclass
class EasyEDALibPartPin:
    """A pin in a saved symbol definition."""

    number: str
    name: str
    pin_type: str = ""


@dataclass
class EasyEDALibPart:
    """One referenced symbol from the project library."""

    lib: str
    part: str
    description: str = ""
    docs: str = ""
    footprints_filter: List[str] = field(default_factory=list)
    fields: Dict[str, str] = field(default_factory=dict)
    pins: List[EasyEDALibPartPin] = field(default_factory=list)


@dataclass
class EasyEDADesignSheet:
    """A sheet occurrence in the compiled design."""

    number: int
    name: str
    tstamps: str
    title: str = ""
    company: str = ""
    revision: str = ""
    date: str = ""


@dataclass
class EasyEDADesignMetadata:
    """Origin of the compiled design."""

    source: str = ""
    date: str = ""
    tool: str = "easyeda_powertoys"
    sheets: List[EasyEDADesignSheet] = field(default_factory=list)


@dataclass
class EasyEDANetClass:
    """A net class declared in the design."""

    name: str
    description: str = ""


@dataclass
class EasyEDANetlist:
    """A mutable, compiled snapshot independent of the PCB net table."""

    nets: List[EasyEDANet] = field(default_factory=list)
    components: List[EasyEDANetlistComponent] = field(default_factory=list)
    libparts: List[EasyEDALibPart] = field(default_factory=list)
    libraries: List[str] = field(default_factory=list)
    net_classes: List[EasyEDANetClass] = field(default_factory=list)
    design_metadata: EasyEDADesignMetadata = field(
        default_factory=EasyEDADesignMetadata
    )

    diagnostics: list[NetlistDiagnostic] = field(default_factory=list, init=False)
    _instances: dict[str, EasyEDASchematicInstance] = field(
        default_factory=dict, init=False, compare=False, repr=False
    )

    _terminal_sources: dict[tuple[str, str], SourceLocation] = field(
        default_factory=dict, init=False, compare=False, repr=False
    )

    def get_net(self, name: str) -> Optional[EasyEDANet]:
        matches = [n for n in self.nets if n.name == name or name in n.aliases]
        if len(matches) > 1 and self._instances:
            sources = tuple(
                t.source for net in matches for t in net.terminals if t.source
            )
            raise AmbiguousLookupError(f"Ambiguous net {name!r} at {sources}", sources)
        return matches[0] if matches else None

    def get_component(self, reference: str) -> Optional[EasyEDANetlistComponent]:
        matches = [c for c in self.components if c.reference == reference]
        if len(matches) > 1 and self._instances:
            sources = tuple(s for c in matches for s in c.sources)
            raise AmbiguousLookupError(
                f"Ambiguous component {reference!r} at {sources}", sources
            )
        return matches[0] if matches else None


_PIN_TYPES = {
    "IN": "input",
    "OUT": "output",
    "BI": "bidirectional",
    "Passive": "passive",
    "Undefined": "unspecified",
}


def _source(model: Schematic, row: dict, path: str) -> SourceLocation:
    return SourceLocation(
        model.project.manifest.parent / row["path"],
        row["line"],
        model.board.uuid,
        row["document"],
        model.project.digest,
        row["id"],
        path,
    )


def _collect_parts(
    model: Schematic,
    result: EasyEDANetlist,
    instances: dict[str, EasyEDASchematicInstance],
) -> None:
    parts = {}
    libraries = {}
    metadata = result.design_metadata
    metadata.source = str(model.project.manifest)
    for path, instance in instances.items():
        page = model.pages[path]
        frame = instance.view.title_block
        metadata.sheets.append(
            EasyEDADesignSheet(
                instance.sheet_number,
                instance.sheet_path,
                instance.sheet_path_uuids,
                title=frame.title if frame else "",
                company=frame.company if frame else "",
                revision=frame.rev if frame else "",
                date=frame.date if frame else "",
            )
        )
        for key, comp in page.components.items():
            if comp.kind != SymbolKind.PART:
                continue
            uid, ref = _component_identity(model, page, comp)
            source = _source(model, comp.record.location(), page.path)
            symbol = comp.symbol
            if symbol.uuid not in libraries:
                (meta,) = symbol.of("META")
                lib = EasyEDALibPart(
                    symbol.uuid,
                    meta.body.get("title") or symbol.uuid,
                    meta.body.get("description") or "",
                )
                attrs = attributes(symbol)
                for pin in symbol.of("PIN"):
                    props = attrs[pin.key[2]]
                    lib.pins.append(
                        EasyEDALibPartPin(
                            value(props, "Pin Number") or "",
                            value(props, "Pin Name") or "",
                            _PIN_TYPES.get(value(props, "Pin Type"), ""),
                        )
                    )
                libraries[symbol.uuid] = lib, attrs
                result.libparts.append(lib)
                result.libraries.append(lib.lib)
            lib, attrs = libraries[symbol.uuid]
            if uid not in parts:
                fields = component_fields(model.project, comp)
                fields["Reference"] = ref
                part = EasyEDANetlistComponent(
                    ref,
                    fields.get("Value", ""),
                    fields.get("Footprint", ""),
                    fields.get("Datasheet", fields.get("UserDocLink", "")),
                    fields.get("Description", ""),
                    fields=fields,
                    libsource_lib=lib.lib,
                    libsource_part=lib.part,
                    libsource_description=lib.description,
                    sheet_path_names=instance.sheet_path,
                    sheet_path_uuids=instance.sheet_path_uuids,
                    instance_uuid=uid,
                    instance_uuids=[uid],
                    properties={
                        k: v
                        for k, v in fields.items()
                        if k
                        not in {
                            "Value",
                            "Reference",
                            "Footprint",
                            "Datasheet",
                            "Description",
                        }
                    },
                    in_bom=component_flag(
                        "Add into BOM", fields.get("Add into BOM", "yes"), source
                    ),
                    on_board=component_flag(
                        "Convert to PCB", fields.get("Convert to PCB", "yes"), source
                    ),
                    dnp=component_flag("DNP", fields.get("DNP", "no"), source),
                )
                parts[uid] = part
                result.components.append(part)
            part = parts[uid]
            part.sources.append(source)
            part.source_occurrences.append((instance.sheet_path_uuids, key))
            numbers = [value(attrs[p.key[2]], "Pin Number") for p in comp.pins]
            part.units.append(EasyEDANetlistComponentUnit(comp.part, numbers))
    result.components.sort(key=lambda c: c.reference)


def _logical_graph(model: Schematic) -> dict:
    try:
        return model.graph(include_pcb=False)
    except UnsupportedBusError as exc:
        raise NetlistError("UNSUPPORTED_BUS", str(exc)) from exc
    except ValueError as exc:
        raise NetlistError("INVALID_GRAPH", str(exc)) from exc


def compile_netlist(
    design: EasyEDADesign, *, _graph: dict | None = None
) -> EasyEDANetlist:
    """Resolve saved logical connectivity without consulting the PCB or a host."""
    if design.top_schematic is None:
        raise ValueError("cannot compile netlist: design has no top schematic loaded")
    model = design._schematic_model()
    graph = _logical_graph(model) if _graph is None else _graph
    if graph["diagnostics"]:
        issue = min(graph["diagnostics"], key=lambda d: d["code"] == "NO_TERMINALS")
        raise NetlistError(issue["code"], str(issue))
    result = EasyEDANetlist()
    instances = {i.sheet_instance_path: i for i in design.schematic_instances()}
    result._instances = instances
    _collect_parts(model, result, instances)
    for bus in graph["buses"]:
        result.diagnostics.append(
            NetlistDiagnostic(
                "BUS_MEMBERS_UNRESOLVED", _source(model, bus["source"], bus["instance"])
            )
        )
    taken = {name for g in graph["groups"] for name in g["names"]}
    for group in graph["groups"]:
        names = group["names"]
        if names:
            primary = group["labels"][0]["name"]
            net = EasyEDANet(
                primary, aliases=[name for name in names if name != primary]
            )
        else:
            first = group["pins"][0]
            stem = "unconnected" if first["nc"] else "Net"
            base = f"{stem}-({first['ref']}-{first['pin']})"
            name = base
            suffix = 1
            while name in taken:
                suffix += 1
                name = f"{base}-{suffix}"
            taken.add(name)
            net = EasyEDANet(name, auto_named=True)
        for pin in group["pins"]:
            terminal = EasyEDANetlistTerminal(
                pin["ref"],
                pin["pin"],
                pin["name"] or "",
                _PIN_TYPES.get(pin["electrical"], ""),
                instances[pin["instance"]].sheet_path_uuids,
                pin["source"]["id"],
                source_symbol_id=pin["owner"]["id"],
            )
            terminal.source = _source(model, pin["source"], pin["instance"])
            terminal.nc = pin["nc"]
            terminal.component_id = pin["component"]
            result._terminal_sources[terminal.component_id, terminal.pin] = (
                terminal.source
            )
            net.add_terminal(terminal)
        net.terminals.sort(key=lambda t: (t.designator, t.pin, t.sheet_path))
        net.graphical = {
            kind: [row["source"]["id"] for row in group[kind]]
            for kind in ("wires", "labels")
        }
        result.nets.append(net)
    result.nets.sort(key=lambda net: net.name)
    for code, net in enumerate(result.nets, 1):
        net.code = code
    return result


@dataclass(frozen=True)
class EasyEDAConnection:
    """One logical terminal with all its physical pads and assigned net routes.

    A schematic-only terminal has no footprint or PCB net. An on-board NC pin
    has pads and an empty PCB net name. Routes describe net assignment, not a
    geometric proof of copper continuity.
    """

    terminal: EasyEDANetlistTerminal
    component: EasyEDANetlistComponent
    occurrence: EasyEDASchematicInstance
    net: EasyEDANet
    footprint: Footprint | None
    pads: tuple[Pad, ...]
    pcb_net_name: str | None
    routes: tuple[Segment | Via | Arc, ...]

    @property
    def schematic(self) -> EasyEDASchematic:
        """The placed page, with instance-specific property overrides."""
        return self.occurrence.view


def _placements(pcb: EasyEDAPcb, parts: dict[str, EasyEDANetlistComponent]):
    footprints = {}
    pads = defaultdict(list)
    seen = set()
    for fp in pcb.footprints:
        uid = fp.native_instance_id
        native = fp._atom.body.get("attrs", {}).get("Unique ID")
        if native and native != uid:
            raise NetlistError("CONFLICTING_ID", f"{native} vs {uid} at {fp.source}")
        if uid in footprints:
            raise NetlistError(
                "DUPLICATE_FOOTPRINT",
                f"{uid} at {fp.source} and {footprints[uid].source}",
            )
        component = parts.get(uid)
        if not component:
            raise NetlistError("MISSING_COMPONENT", f"{uid!r} at {fp.source}")
        if (
            not component.on_board
            or fp.get_property_value("Reference") != component.reference
        ):
            raise NetlistError(
                "FOOTPRINT_MISMATCH", f"{uid} at {fp.source} and {component.sources}"
            )
        footprints[uid] = fp
        try:
            placed = fp.pads
        except ValueError as exc:
            library = pcb.design.project.source.documents.get(fp.library_link)
            if library:
                for row in library[0].of("PAD"):
                    key = fp.uuid, row.body.get("num"), row.key[2]
                    if key not in pcb._pad_nets:
                        raise NetlistError(
                            "MISSING_PAD_NET", f"{key} at {fp.source}"
                        ) from exc
            raise NetlistError("INVALID_PAD", f"{exc} at {fp.source}") from exc
        for pad in placed:
            key = (fp.uuid, pad.number, pad.local_id)
            if (
                pad.source is None
                or pad.source.instance_path != fp.uuid
                or pad.source.document_uuid != fp.library_link
                or pad.net._owner is not pcb._token
                or key in seen
                or key not in pcb._pad_nets
            ):
                raise NetlistError("PAD_MISMATCH", f"{key} at {pad.source}")
            seen.add(key)
            if pad.number:
                pads[uid, pad.number].append(pad)
            elif pad.net:
                raise NetlistError("ANONYMOUS_PAD_NET", f"{key} at {pad.source}")
    if extra := pcb._pad_nets.keys() - seen:
        raise NetlistError("MISSING_PAD", f"{sorted(extra)} at {pcb.source}")
    return footprints, pads


def connections(design: EasyEDADesign) -> list[EasyEDAConnection]:
    """Join by native occurrence and pin, retaining duplicate physical lands."""
    nl = design.to_netlist()
    parts = {part.instance_uuid: part for part in nl.components}
    pcb = design.pcb
    routes = defaultdict(list)
    if pcb is not None:
        footprints, pads = _placements(pcb, parts)
        table = pcb.net_table()
        for group in (pcb.segments, pcb.vias, pcb.arcs):
            for route in group:
                if name := table.name_of(route.net):
                    routes[name].append(route)
    else:
        footprints, pads = {}, {}
    by_name = {name: tuple(items) for name, items in routes.items()}
    claimed = {}
    unmatched = nl._terminal_sources.copy()
    results = []
    for net in nl.nets:
        assigned = {}
        for t in net.terminals:
            part = parts.get(t.component_id)
            occurrence = nl._instances.get(t.source.instance_path) if t.source else None
            if (
                part is None
                or occurrence is None
                or occurrence.sheet_path_uuids != t.sheet_path
                or part.reference != t.designator
                or (t.sheet_path, t.source_symbol_id) not in part.source_occurrences
                or t.source_pin_id != t.source.record_id
                or unmatched.pop((t.component_id, t.pin), None) is not t.source
            ):
                raise NetlistError(
                    "TERMINAL_MISMATCH", f"{t.designator}.{t.pin} at {t.source}"
                )
            fp = footprints.get(t.component_id)
            matches = tuple(pads.pop((t.component_id, t.pin), ()))
            name = None
            if pcb is not None and part.on_board:
                if fp is None:
                    raise NetlistError(
                        "MISSING_FOOTPRINT", f"{t.component_id} at {t.source}"
                    )
                if not matches:
                    raise NetlistError(
                        "MISSING_PAD", f"{t.designator}.{t.pin} at {fp.source}"
                    )
                for pad in matches:
                    name = table.name_of(pad.net)
                    if t.nc and name:
                        raise NetlistError("NC_CONNECTED", f"{name} at {pad.source}")
                    if not t.nc and not name:
                        raise NetlistError(
                            "MISSING_NET", f"{t.designator}.{t.pin} at {pad.source}"
                        )
                    if name:
                        assigned[name] = pad.source
            results.append(
                EasyEDAConnection(
                    t, part, occurrence, net, fp, matches, name, by_name.get(name, ())
                )
            )
        if len(assigned) > 1:
            raise NetlistError("SPLIT_NET", f"{net.name} maps to {assigned}")
        for name, source in assigned.items():
            if name in claimed:
                raise NetlistError(
                    "SHORTED_NET", f"{name} at {source} and {claimed[name][1]}"
                )
            claimed[name] = net, source
    if unmatched:
        key, source = next(iter(unmatched.items()))
        raise NetlistError("MISSING_TERMINAL", f"{key} at {source}")
    if pads:
        key, unused = next(iter(pads.items()))
        raise NetlistError("MISSING_TERMINAL", f"{key} at {unused[0].source}")
    for name, (net, source) in claimed.items():
        if not net.auto_named and name != net.name and name not in net.aliases:
            raise NetlistError("NET_MISMATCH", f"{net.name} vs {name} at {source}")
        if name not in table.ordinal_by_name:
            raise NetlistError("UNDECLARED_NET", f"{name} at {source}")
    return results
