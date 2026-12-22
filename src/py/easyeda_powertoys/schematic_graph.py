"""Compile saved pin groups before consulting the board or a native report."""

from __future__ import annotations

import math
import re
from collections import defaultdict

from .eprj3 import decode
from .schematic import Component, Page, Schematic, SymbolKind, attributes, value


def _number(n):
    if isinstance(n, bool) or not isinstance(n, (float, int)) or not math.isfinite(n):
        raise ValueError(f"Invalid schematic coordinate {n}")
    return n


def _xy(body, prefix=""):
    direction = body.get("yAxisDirection", "down")
    if direction not in ("up", "down"):
        raise ValueError(f"Unknown axis {direction}")
    x = _number(body[prefix + "X" if prefix else "x"])
    y = _number(body[prefix + "Y" if prefix else "y"])
    return x, y if direction == "up" else -y


def _point(path, xy):
    return path, round(xy[0], 8), round(xy[1], 8)


def _terminal(page, comp, pin):
    cx, cy = _xy(comp.record.body)
    x, y = _xy(pin.body)
    a = math.radians(_number(comp.record.body["rotation"]))
    if comp.record.body.get("isMirror"):
        x = -x
    return _point(
        page.path,
        (
            cx + x * math.cos(a) - y * math.sin(a),
            cy + x * math.sin(a) + y * math.cos(a),
        ),
    )


class _Nodes:
    def __init__(self):
        self.links = {}

    def root(self, key):
        while key in self.links:
            parent = self.links[key]
            self.links[key] = self.links.get(parent, parent)
            key = parent
        return key

    def join(self, a, b):
        a, b = self.root(a), self.root(b)
        if a != b:
            self.links[b] = a


def _wire(page, record, lines):
    if not lines:
        raise ValueError(f"Missing LINE for {record.location()}")
    nodes = _Nodes()
    points = set()
    for line in lines:
        a, b = (_point(page.path, _xy(line.body, field)) for field in ("start", "end"))
        if a == b:
            raise ValueError(f"Zero length line {line.location()}")
        nodes.join(a, b)
        points.update([a, b])
    if len({nodes.root(p) for p in points}) != 1:
        raise ValueError(f"Disconnected line group {record.location()}")
    return sorted(points)


class UnsupportedBusError(ValueError):
    """The saved bus expression cannot be expanded safely."""


def _bus(page, row, lines, labels):
    _wire(page, row, lines)
    members = []
    for label in labels:
        name = label.body.get("value")
        match = (
            re.fullmatch(r"(.+)\[(\d+):(\d+)\]", name)
            if isinstance(name, str)
            else None
        )
        if not match:
            raise UnsupportedBusError(f"Unsupported bus range at {label.location()}")
        start, end = int(match[2]), int(match[3])
        if abs(end - start) > 65535:
            raise UnsupportedBusError(f"Excessive bus range at {label.location()}")
        step = 1 if start <= end else -1
        members.extend(f"{match[1]}{i}" for i in range(start, end + step, step))
    entries = []
    for key, entry in row.body["busEntry"].items():
        entries.append(
            {
                "id": key,
                "order": entry["order"],
                "point": list(_xy(entry, "point")),
                "rotation": entry["rotation"],
            }
        )
    return {
        "source": row.location(),
        "instance": page.path,
        "members": members,
        "entries": entries,
        "labels": [a.location() for a in labels],
        "lines": [a.location() for a in lines],
    }


def _component_identity(
    schematic: Schematic, page: Page, comp: Component
) -> tuple[str, str]:
    """Resolve logical identity for both pin-bearing and pinless components."""
    if not comp.uid or not comp.ref:
        raise ValueError(f"Missing component identity at {comp.record.location()}")
    if not page.parent or page.overlay:
        return comp.uid, comp.ref
    ref = comp.ref
    ancestor = page
    while ancestor.parent:
        parent, block = ancestor.parent
        ancestor = schematic.pages[parent]
        designator = ancestor.components[block].ref
        if not designator:
            raise ValueError(f"Missing block reference at {parent}/{block}")
        ref = f"{ref}${designator}"
    return f"{page.path}/{comp.uid}", ref


class _Circuit:
    def __init__(self, schematic):
        self.schematic = schematic
        self.nodes = _Nodes()
        self.pins = []
        self.labels = []
        self.wires = []
        self.buses = []
        self.diagnostics = []
        self.parts = {}
        self.ports = {}
        self.ports_used = set()
        settings = [
            a
            for copies in schematic.project.documents.values()
            if copies[0].kind == "CONFIG"
            for a in copies[0].of("UNIVERSAL")
        ]
        if len(settings) > 1:
            raise ValueError("Ambiguous schematic settings")
        config = schematic.project.config
        defaults = {}
        if config is not None:
            if not isinstance(config, dict) or not isinstance(
                config.get("settings", {}), dict
            ):
                raise ValueError("Invalid manifest settings")
            options = config.get("settings", {})
            if "UNIVERSAL" in options:
                entry = options["UNIVERSAL"]
                if (
                    not isinstance(entry, dict)
                    or entry.get("dataType", "UNIVERSAL") != "UNIVERSAL"
                    or not isinstance(entry.get("data"), dict)
                ):
                    raise ValueError("Invalid UNIVERSAL settings")
                defaults = entry["data"]
        supplied = settings[0].body if settings else {}
        self.settings = {**defaults, **supplied}
        for key in (
            "netLabelCrossPageConnection",
            "netFlagCrossLayerConnection",
            "wireMultipleNet",
        ):
            for source in (defaults, supplied):
                if key in source and type(source[key]) is not bool:
                    raise ValueError(f"Invalid {key}")
            if key in defaults and key in supplied and defaults[key] != supplied[key]:
                raise ValueError(f"Contradictory schematic settings for {key}")

    def label(self, point, row, scope):
        name = row.body["value"]
        if not isinstance(name, str) or not name:
            raise ValueError(f"Empty label at {row.location()}")
        self.nodes.join(point, ("label", scope, name))
        self.labels.append(
            (
                point,
                {
                    "name": name,
                    "scope": scope,
                    "source": row.location(),
                    "instance": point[0],
                },
            )
        )

    def wiring(self, page):
        sheet = page.document
        lines = defaultdict(list)
        labels = defaultdict(list)
        scope = (
            page.scope
            if self.settings.get("netLabelCrossPageConnection")
            else page.path
        )
        for row in sheet.of("LINE"):
            lines[row.body["lineGroup"]].append(row)
        for row in sheet.of("ATTR"):
            if row.body["key"] == "_NETLABEL_":
                self.label(_point(page.path, _xy(row.body)), row, scope)
            elif row.body["key"] == "NET":
                labels[row.body["parentId"]].append(row)
        for row in sheet.of("BUS") + sheet.of("WIRE"):
            key = row.key[2]
            segments, names = lines.pop(key, []), labels.pop(key, [])
            if row.key[1] == "BUS":
                self.buses.append(_bus(page, row, segments, names))
                continue
            points = _wire(page, row, segments)
            for pos in points[1:]:
                self.nodes.join(points[0], pos)
            for name in names:
                self.label(points[0], name, scope)
            self.wires.append(
                (
                    points[0],
                    {
                        "instance": page.path,
                        "source": row.location(),
                        "lines": [a.location() for a in segments],
                    },
                )
            )
        for unused in (lines, labels):
            if unused:
                raise ValueError(
                    f"Missing wire or bus at {next(iter(unused.values()))[0].location()}"
                )

    def component(self, page, key, comp, overrides):
        kind = comp.kind
        if kind in (SymbolKind.FRAME, SymbolKind.GRAPHIC):
            return
        attrs = attributes(comp.symbol)
        points = []
        if kind == SymbolKind.PART:
            component_id, ref = _component_identity(self.schematic, page, comp)
            extra = {}
            if page.parent and not page.overlay:
                extra["binding"] = {
                    "symbol": comp.symbol.uuid,
                    "device": value(comp.attrs, "Device"),
                    "source_uid": comp.uid,
                }
            identity = comp.ref, comp.symbol.uuid
            existing, parts = self.parts.setdefault(component_id, (identity, set()))
            if existing != identity or comp.part in parts:
                raise ValueError(
                    f"Repeated component {comp.uid} at {comp.record.location()}"
                )
            parts.add(comp.part)
        for pin in comp.pins:
            p = _terminal(page, comp, pin)
            points.append(p)
            fields = attrs[pin.key[2]]
            pin_name = value(fields, "Pin Name")
            if kind == SymbolKind.SHORT:
                self.nodes.join(points[0], p)
            elif kind == SymbolKind.BLOCK:
                port = page.path, key, pin_name
                if not pin_name or port in self.ports:
                    raise ValueError(f"Ambiguous block port at {pin.location()}")
                self.ports[port] = p
            elif kind in (SymbolKind.FLAG, SymbolKind.PORT):
                name = comp.attrs.get("Name")
                global_name = comp.attrs.get("Global Net Name")
                if not name:
                    raise ValueError(f"Missing flag name at {comp.record.location()}")
                scope = self.schematic.board.uuid
                if kind == SymbolKind.PORT and page.parent:
                    port = (*page.parent, name.body["value"])
                    if port not in self.ports:
                        raise ValueError(
                            f"Missing parent port {port} at {name.location()}"
                        )
                    self.nodes.join(p, self.ports[port])
                    self.ports_used.add(port)
                    scope = page.scope
                elif kind == SymbolKind.FLAG and not self.settings.get(
                    "netFlagCrossLayerConnection", True
                ):
                    scope = page.scope
                if global_name and global_name.body.get("value"):
                    self.label(p, global_name, self.schematic.board.uuid)
                else:
                    self.label(p, name, scope)
            else:
                owner = f"{key}-{pin.key[2]}"
                nc = overrides.pop(owner, fields.get("NO_CONNECT"))
                if nc and nc.body.get("value") not in ("yes", "no"):
                    raise ValueError(f"Unknown NO_CONNECT at {nc.location()}")
                number = value(fields, "Pin Number")
                if not isinstance(number, str) or not number:
                    raise ValueError(f"Missing pin number at {pin.location()}")
                electrical = value(fields, "Pin Type")
                if pin.body.get("display") is False and electrical == "Power":
                    self.diagnostics.append(
                        {
                            "code": "HIDDEN_POWER_UNRESOLVED",
                            "instance": page.path,
                            "source": pin.location(),
                        }
                    )
                self.pins.append(
                    (
                        p,
                        {
                            "instance": page.path,
                            "component": component_id,
                            "ref": ref,
                            **extra,
                            "pin": number,
                            "name": pin_name,
                            "electrical": electrical,
                            "point": list(p[1:]),
                            "nc": bool(nc and nc.body["value"] == "yes"),
                            "nc_source": nc.location() if nc else None,
                            "source": pin.location(),
                            "owner": comp.record.location(),
                            "number_source": fields["Pin Number"].location(),
                            "pads": [],
                        },
                    )
                )
        if kind in (SymbolKind.FLAG, SymbolKind.PORT) and len(points) != 1:
            raise ValueError(f"Expected one flag pin at {comp.record.location()}")
        if kind in (SymbolKind.SHORT, SymbolKind.BLOCK) and not points:
            raise ValueError(f"Missing pins at {comp.record.location()}")

    def collect(self):
        for page in self.schematic.pages.values():
            self.wiring(page)
            overrides = {
                k: v["NO_CONNECT"] for k, v in page.attrs.items() if "NO_CONNECT" in v
            }
            for key, comp in page.components.items():
                self.component(page, key, comp, overrides)
            if overrides:
                raise ValueError(
                    f"Unknown NC pin at {next(iter(overrides.values())).location()}"
                )
        connected = {
            self.nodes.root(p) for p, _ in self.wires + self.pins + self.labels
        }
        for key in self.ports.keys() - self.ports_used:
            if self.nodes.root(self.ports[key]) in connected:
                page, block, _ = key
                owner = self.schematic.pages[page].components[block]
                raise ValueError(
                    f"Unbound child port {key} at {owner.record.location()}"
                )

    def groups(self):
        groups = defaultdict(lambda: {"pins": [], "labels": [], "wires": []})
        for key, rows in [
            ("pins", self.pins),
            ("wires", self.wires),
            ("labels", self.labels),
        ]:
            for point, record in rows:
                groups[self.nodes.root(point)][key].append(record)
        seen = set()
        for group in groups.values():
            names = sorted({label["name"] for label in group["labels"]})
            group["names"] = names
            pins = group["pins"]
            pins.sort(key=lambda p: (p["component"], p["pin"]))
            if not pins:
                self.diagnostics.append(
                    {
                        "code": "NO_TERMINALS",
                        "source": (group["wires"] or group["labels"])[0]["source"],
                    }
                )
            if len(names) > 1 and not self.settings.get("wireMultipleNet"):
                self.diagnostics.append(
                    {"code": "CONFLICTING_LABELS", "labels": group["labels"]}
                )
            for pin in pins:
                key = pin["component"], pin["pin"]
                if key in seen:
                    self.diagnostics.append(
                        {
                            "code": "DUPLICATE_PIN",
                            "source": pin["source"],
                            "pin": list(key),
                        }
                    )
                seen.add(key)
                if pin["nc"] and (len(pins) > 1 or group["wires"] or names):
                    self.diagnostics.append(
                        {"code": "NC_CONNECTED", "source": pin["nc_source"]}
                    )
                elif (
                    not pin["nc"]
                    and len(pins) == 1
                    and not group["wires"]
                    and not names
                ):
                    self.diagnostics.append(
                        {
                            "code": "MISSING_WIRE",
                            "source": pin["owner"],
                            "pin": pin["pin"],
                        }
                    )
        return sorted(
            groups.values(),
            key=lambda g: [(p["component"], p["pin"]) for p in g["pins"]],
        )


def _pads(schematic, groups, diagnostics):
    pcb = schematic.board.pcb
    attrs = attributes(pcb)
    instances = {}
    expected = {}
    for comp in pcb.of("COMPONENT"):
        key = comp.key[2]
        props = attrs[key]
        uid = comp.body.get("attrs", {}).get("Unique ID") or value(props, "Unique ID")
        if not uid or uid in instances.values():
            raise ValueError(f"Ambiguous PCB identity at {comp.location()}")
        instances[key] = uid
        footprint = schematic.project.documents[value(props, "Footprint")][0]
        for pad in footprint.of("PAD"):
            if pad.body["num"]:
                expected[key, pad.body["num"], pad.key[2]] = pad
    physical = defaultdict(list)
    for row in pcb.of("PAD_NET"):
        _, owner, num, local = decode(row.key[2])
        net = row.body["padNet"]
        if not isinstance(net, str) or (not num and net):
            raise ValueError(f"Invalid pad net at {row.location()}")
        if num:
            pad = expected.pop((owner, num, local))
            physical[instances[owner], num].append(
                {
                    "pad": local,
                    "net": net,
                    "source": row.location(),
                    "definition": pad.location(),
                    "ref": value(attrs[owner], "Designator"),
                }
            )
    for key, pad in expected.items():
        diagnostics.append(
            {"code": "MISSING_PAD_NET", "source": pad.location(), "instance": key[0]}
        )
    assigned = {}
    for group in groups:
        nets = set()
        for pin in group["pins"]:
            key = pin["component"], pin["pin"]
            pin["pads"] = physical.pop(key, [])
            if not pin["pads"]:
                diagnostics.append(
                    {"code": "MISSING_PAD", "pin": list(key), "source": pin["owner"]}
                )
            for pad in pin["pads"]:
                if pad["ref"] != pin["ref"] or bool(pad["net"]) == pin["nc"]:
                    diagnostics.append(
                        {
                            "code": "PAD_MISMATCH",
                            "pin": list(key),
                            "source": pad["source"],
                        }
                    )
                if pad["net"]:
                    nets.add(pad["net"])
        group["pcb_names"] = sorted(nets)
        for net in sorted(nets):
            if len(nets) > 1 or net in assigned:
                diagnostics.append(
                    {
                        "code": "WRONG_NET",
                        "net": net,
                        "names": group["names"],
                        "source": group["pins"][0]["owner"],
                        "other": assigned.get(net),
                    }
                )
            assigned[net] = group["pins"][0]["owner"]
    for key, pads in physical.items():
        diagnostics.append(
            {"code": "MISSING_PIN", "pin": list(key), "source": pads[0]["source"]}
        )


def compile_graph(schematic: Schematic, *, include_pcb=True) -> dict:
    circuit = _Circuit(schematic)
    circuit.collect()
    groups = circuit.groups()
    if include_pcb and schematic.board.pcbs:
        _pads(schematic, groups, circuit.diagnostics)
    return {
        "source": "saved files",
        "baseline": schematic.project.digest,
        "board": schematic.board.uuid,
        "instances": list(schematic.pages),
        "coordinates": "0.01 inch, document, Y up",
        "pcb": schematic.board.pcb.uuid
        if include_pcb and schematic.board.pcbs
        else None,
        "groups": groups,
        "buses": circuit.buses,
        "settings": circuit.settings,
        "diagnostics": circuit.diagnostics,
    }


def connection_key(graph: dict) -> list:
    """Comparable terminal partitions, including NC singletons and physical pad IDs."""
    if graph["diagnostics"]:
        raise ValueError(f"Unresolved schematic: {graph['diagnostics'][0]}")
    return sorted(
        sorted(
            (
                p["component"],
                p["ref"],
                p["pin"],
                p["instance"],
                p["nc"],
                tuple(sorted((pad["pad"], pad["net"]) for pad in p["pads"])),
            )
            for p in group["pins"]
        )
        for group in graph["groups"]
    )


def compare_netlist(graph: dict, report: dict) -> dict:
    """Compare pin partitions from one root board's JLCEDA readings.

    A CBB definition has its own board and netlist. Only root pages carry
    the complete assembled netlist. Generated CBB IDs are session data.
    """
    connection_key(graph)
    if report.get("project_sha256", graph["baseline"]) != graph["baseline"]:
        raise ValueError("Report belongs to a different saved project")
    if graph["pcb"] and report["pcb"] != graph["pcb"]:
        raise ValueError("Different PCB in native report")
    pages = {path.rsplit("_$", 1)[1] for path in graph["instances"] if "~" not in path}
    if not pages <= set(report["sheets"]):
        raise ValueError("Missing root sheet in native report")
    expected = []
    mappings = {}
    for group in graph["groups"]:
        terminals = []
        for pin in group["pins"]:
            if binding := pin.get("binding"):
                key = pin["ref"], binding["symbol"], binding["device"]
                if (
                    not all(key)
                    or mappings.setdefault(key, pin["component"]) != pin["component"]
                ):
                    raise ValueError(f"Ambiguous module mapping {key}")
            terminals.append((pin["component"], pin["ref"], pin["pin"], pin["nc"]))
        expected.append(sorted(terminals))
    expected.sort()
    if not expected:
        raise ValueError("No terminals to compare")
    differences = []
    mapped = {}
    for page in sorted(pages):
        by_net = defaultdict(list)
        identities = {}
        for uid, part in report["sheets"][page]["netlist"]["components"].items():
            props = part["props"]
            ref = props["Designator"]
            key = ref, props.get("Symbol"), props.get("Device")
            owner = mappings.get(key, uid)
            if owner in identities or props.get("Unique ID", uid) != uid:
                raise ValueError(f"Ambiguous generated component {uid} on {page}")
            identities[owner] = uid
            if key in mappings and mapped.setdefault(owner, uid) != uid:
                raise ValueError(f"Inconsistent generated ID for {owner}")
            for pin, info in part["pinInfoMap"].items():
                net = info["net"]
                if not pin or not isinstance(net, str):
                    raise ValueError(f"Invalid native terminal on {page}: {uid}/{pin}")
                by_net[net or (uid, pin)].append((owner, ref, pin, not net))
        seen = sorted(sorted(group) for group in by_net.values())
        if seen != expected:
            differences.append(
                {
                    "page": page,
                    "missing": [g for g in expected if g not in seen],
                    "unexpected": [g for g in seen if g not in expected],
                }
            )
    result = {
        "pages": sorted(pages),
        "groups": len(expected),
        "pins": sum(map(len, expected)),
        "differences": differences,
    }
    if mapped:
        result["generated_ids"] = mapped
    return result
