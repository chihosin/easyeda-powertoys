"""Pair saved PCB mounting holes with their own pinless schematic parts."""

from __future__ import annotations

import codecs
import tempfile
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from . import native
from .client import Client
from .eprj3 import Project, decode
from .schematic import Schematic, SymbolKind, attributes, value
from .schematic_edit import _attribute_id
from .schematic_graph import _number, _xy, connection_key
from .transaction import patch, publish_copy, publish_directory


def _definition(project, uid, kind):
    copies = project.documents.get(uid)
    if not copies or copies[0].kind != kind:
        raise ValueError(f"Missing embedded {kind} {uid!r}")
    return copies[0]


def _is_drill(pad):
    hole = pad.get("hole")
    return (
        pad.get("num") == ""
        and not pad.get("netName")
        and pad.get("plated") is False
        and pad.get("layerId") == 12
        and isinstance(hole, dict)
        and hole.get("holeType") in ("ROUND", "SLOT")
        and _number(hole.get("width")) > 0
        and _number(hole.get("height")) > 0
    )


def _channel(component, props):
    stored = component.body.get("attrs", {}).get("Channel ID")
    field = value(props, "Channel ID")
    if stored and field and stored != field:
        raise ValueError(f"Conflicting Channel ID at {component.location()}")
    return stored or field


def _hole(project, component, props, ref):
    uid = component.body.get("attrs", {}).get("Unique ID") or value(props, "Unique ID")
    if (
        not isinstance(uid, str)
        or not uid.strip()
        or value(props, "Unique ID", uid) != uid
    ):
        raise ValueError(f"Missing or conflicting Unique ID on {ref}")
    device = _definition(project, value(props, "Device"), "DEVICE")
    (meta,) = device.of("META")
    data = meta.body["attributes"]
    fp = _definition(project, value(props, "Footprint"), "FOOTPRINT")
    if not isinstance(data, dict) or data.get("Footprint") != fp.uuid:
        raise ValueError(f"Device and PCB footprints differ for {ref}")
    for key, expected in (("Add into BOM", "no"), ("Convert to PCB", "yes")):
        if data.get(key) != expected or value(props, key, expected) != expected:
            raise ValueError(f"{ref} requires {key} = {expected}")
    pads = fp.of("PAD")
    if not pads or not all(_is_drill(p.body) for p in pads):
        raise ValueError(f"{ref} requires unnumbered, unconnected non-plated holes")
    symbol = _definition(project, data.get("Symbol"), "SYMBOL")
    if value(props, "Symbol", symbol.uuid) != symbol.uuid:
        raise ValueError(f"Device and PCB symbols differ for {ref}")
    (info,) = symbol.of("META")
    parts = symbol.of("PART")
    if (
        info.body["docType"] != SymbolKind.PART
        or len(parts) != 1
        or not parts[0].key[2]
        or symbol.of("PIN")
    ):
        raise ValueError(f"{ref} requires a single-part symbol without pins")
    return {
        "ref": ref,
        "unique_id": uid,
        "device": device.uuid,
        "symbol": symbol.uuid,
        "part": parts[0].key[2],
        "footprint": fp.uuid,
    }


def _append(doc, sheet, hole, ticket, z, bbox):
    ref, uid = hole["ref"], hole["unique_id"]
    x, y = hole["x"], hole["y"]
    owner = _attribute_id(sheet, uid, "COMPONENT")
    if any(h.get("id") == owner or b.get("parentId") == owner for h, b in doc):
        raise ValueError(f"Component ID collision on {ref}")
    left, bottom, right, top = map(_number, bbox)
    doc.append(
        (
            {"type": "COMPONENT", "ticket": ticket, "id": owner},
            {
                "partId": hole["part"],
                "x": x,
                "y": y,
                "rotation": 0,
                "isMirror": False,
                "zIndex": z,
                "yAxisDirection": "up",
                "attrs": {
                    "Devices": "[]",
                    "Footprints": "[]",
                    "Symbols": "[]",
                    "pinClass": {},
                    "differentialPairClass": {},
                },
            },
        )
    )
    fields = {
        "Symbol": hole["symbol"],
        "Device": hole["device"],
        "Unique ID": uid,
        "Footprint": hole["footprint"],
        "Designator": ref,
    }
    if "channel_id" in hole:
        fields["Channel ID"] = hole["channel_id"]
    for i, (key, val) in enumerate(fields.items(), 1):
        visible = key == "Designator"
        doc.append(
            (
                {
                    "type": "ATTR",
                    "ticket": ticket,
                    "id": _attribute_id(sheet, owner, key),
                },
                {
                    "parentId": owner,
                    "key": key,
                    "value": val,
                    "keyVisible": False,
                    "valueVisible": visible,
                    "x": x + min(left, right) if visible else None,
                    "y": y + max(top, bottom) + 2 if visible else None,
                    "align": "LEFT_BOTTOM",
                    "rotation": 0,
                    "yAxisDirection": "up",
                    "zIndex": i,
                    "locked": False,
                    "fontSize": None,
                    "fontFamily": None,
                    "color": None,
                    "fillColor": None,
                    "italic": False,
                    "underline": False,
                    "fontWeight": False,
                    "strikeout": False,
                },
            )
        )


def _plan(schematic, sheet, placements):
    project = schematic.project
    pages = [p for p in schematic.pages.values() if p.document.uuid == sheet]
    if len(pages) != 1 or pages[0].parent or pages[0].overlay:
        raise ValueError("Select a unique top-level sheet without an instance overlay")
    if not isinstance(placements, Mapping) or not placements:
        raise ValueError("Select at least one mounting hole")
    target = pages[0].document
    pcb = schematic.board.pcb
    attrs = attributes(pcb)
    components = pcb.of("COMPONENT")
    channels = Counter(_channel(c, attrs[c.key[2]]) for c in components)
    pad_nets = {
        tuple(decode(a.key[2])[1:]): a.body["padNet"] for a in pcb.of("PAD_NET")
    }
    existing = [c for p in schematic.pages.values() for c in p.components.values()]
    holes = []
    occupied = {_xy(c.record.body) for c in pages[0].components.values()}
    for ref, (x, y) in placements.items():
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError("Expected a PCB designator")
        matches = [c for c in components if value(attrs[c.key[2]], "Designator") == ref]
        if len(matches) != 1:
            raise ValueError(f"Unknown or ambiguous PCB designator {ref}")
        component = matches[0]
        hole = _hole(project, component, attrs[component.key[2]], ref)
        channel = _channel(component, attrs[component.key[2]])
        if channel:
            if (
                not isinstance(channel, str)
                or not channel.strip()
                or channels[channel] != 1
            ):
                raise ValueError(f"Ambiguous PCB Channel ID for {ref}")
            hole["channel_id"] = channel
        pads = project.documents[hole["footprint"]][0].of("PAD")
        if any(pad_nets.get((component.key[2], "", p.key[2])) != "" for p in pads):
            raise ValueError(f"Missing or connected pad assignment for {ref}")
        if any(c.ref == ref or c.uid == hole["unique_id"] for c in existing):
            raise ValueError(f"{ref} or its Unique ID already exists on the schematic")
        point = _number(x), _number(y)
        if point in occupied:
            raise ValueError(f"Occupied symbol anchor for {ref}")
        occupied.add(point)
        holes.append(dict(hole, x=x, y=y))

    path = target.atoms[0].path
    stream = project.streams[path]
    docs = stream.documents()
    doc = docs[sheet]
    ticket = max(a.header.get("ticket", 0) for a in stream.atoms)
    z = max(b.get("zIndex") or 0 for h, b in doc)
    for i, hole in enumerate(holes, 1):
        (part,) = project.documents[hole["symbol"]][0].of("PART")
        _append(
            doc, sheet, hole, ticket + i, z + i, part.body.get("BBOX", [0, 0, 0, 0])
        )
    raw = patch(stream, docs)
    missing = dict.fromkeys(
        h[k]
        for h in holes
        for k in ("symbol", "footprint", "device")
        if h[k] not in docs
    )
    if missing:
        definitions = {
            uid: [(a.header, a.body) for a in project.documents[uid][0].atoms]
            for uid in missing
        }
        bom = codecs.BOM_UTF8 if raw.startswith(codecs.BOM_UTF8) else b""
        lines = raw[len(bom) :].splitlines(keepends=True)
        lines.insert(
            target.atoms[0].line - 1, native.encode_documents(definitions).encode()
        )
        raw = bom + b"".join(lines)
    return holes, {path: raw}


def _verify_parts(report, sheet, holes):
    components = report["sheets"][sheet]["netlist"]["components"]
    for hole in holes:
        part = components.get(hole["unique_id"])
        expected = {
            "Designator": hole["ref"],
            "Device": hole["device"],
            "Symbol": hole["symbol"],
            "Footprint": hole["footprint"],
            "Convert to PCB": "yes",
            "Add into BOM": "no",
        }
        if "channel_id" in hole:
            expected["Channel ID"] = hole["channel_id"]
        if (
            not part
            or part["pinInfoMap"] != {}
            or any(part["props"].get(k) != v for k, v in expected.items())
        ):
            raise ValueError(f"Unexpected native schematic binding for {hole['ref']}")


def pair_mounting_holes(
    manifest: Path,
    *,
    expected_digest: str,
    sheet: str,
    placements: Mapping[str, tuple[float, float]],
    destination: Path | None = None,
    client: Client | None = None,
) -> dict:
    """Preview or copy a board with its pinless symbols added on one sheet.

    Map designators to schematic (x, y) anchors in 0.01 inch units, Y up.
    Applying requires a fresh directory and a HALF_OFFLINE client. Inspect
    status and check.json before using the returned project.
    """
    project = Project.read(Path(manifest))
    if project.digest != expected_digest:
        raise ValueError("Stale project")
    schematic = Schematic(project)
    holes, updates = _plan(schematic, sheet, placements)
    before = connection_key(schematic.graph())
    result = {
        "status": "preview",
        "baseline": project.digest,
        "sheet": sheet,
        "holes": holes,
    }
    if destination is None:
        return result

    out = Path(destination)
    if (
        ".." in out.parts
        or out.exists()
        or out.is_symlink()
        or out.parent.is_symlink()
        or out.resolve().is_relative_to(project.manifest.parent)
    ):
        raise ValueError("Choose a new directory outside the project")
    if client is None:
        raise ValueError("Supply a HALF_OFFLINE client to apply")
    native._require_edit_client(client)

    def validate(path):
        candidate = Project.read(path)
        native.validate_sources(client, candidate)
        if connection_key(Schematic(candidate).graph()) != before:
            raise ValueError("Electrical connections changed")

    path = out / "project" / project.manifest.name
    receipt = out / "check.json"
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        folder = Path(tmp) / "bundle"
        folder.mkdir()
        staged = publish_copy(
            project.manifest, folder / "project", expected_digest, updates, validate
        )
        candidate = Project.read(staged)
        staged_check = folder / "check.json"
        summary, _ = native._write_project_check(
            client, staged, staged_check, published_at=receipt
        )
        evidence = native.read_check(staged_check, candidate)
        if native.project_digest(staged) != candidate.digest:
            raise ValueError("Checked project changed")
        if not native._summary_matches(summary, evidence["summary"]):
            raise ValueError("Native check summary mismatch")
        if summary["status"] in ("passed", "warnings"):
            _verify_parts(evidence["report"], sheet, holes)
        if native.project_digest(project.manifest) != expected_digest:
            raise ValueError("Original project changed")
        publish_directory(folder, out)
    return {
        **result,
        "status": summary["status"],
        "manifest": str(path),
        "check": str(receipt),
        "summary": summary,
    }
