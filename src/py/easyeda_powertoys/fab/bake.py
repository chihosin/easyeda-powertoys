"""Attach visual aids to non-electrical layers of a project copy."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass

from ..eprj3 import Project, compact, decode
from ..pcb import PCB
from ..transaction import patch, publish_copy
from .paths import MIL
from .virtual import KEYS


@dataclass(frozen=True)
class BakeVirtualLayersOptions:
    layers: tuple[str, ...] = KEYS[:-2]
    layer_map: dict[str, str] | None = None
    virtual_options: dict | None = None
    clear_existing: bool = True
    force: bool = False


def _id(uid, layer, body):
    digest = hashlib.sha256(compact([uid, layer, body]).encode()).hexdigest()
    return f"emv1{KEYS.index(layer):02d}{digest[:22]}"


def owned(uid, key, body):
    if (
        not isinstance(key, str)
        or len(key) != 28
        or not key.startswith("emv1")
        or not key[4:6].isascii()
        or not key[4:6].isdigit()
    ):
        return None
    i = int(key[4:6])
    if (
        i < len(KEYS)
        and body.get("layerId") in {9, 10}
        and body.get("netName") == ""
        and key == _id(uid, KEYS[i], body)
    ):
        return KEYS[i]
    return None


def _path(points, pose):
    def n(x):
        return round(x, 7)

    result = []
    for p in points:
        x, y, a = p.x, -p.y, p.angle
        if pose:
            x -= pose["x"] * MIL
            y -= pose["y"] * MIL
            c = math.cos(math.radians(pose["angle"]))
            s = math.sin(math.radians(pose["angle"]))
            x, y = x * c + y * s, y * c - x * s
            if pose["layerId"] == 2:
                y, a = -y, -a
        if result:
            result.extend(["ARC", a] if a else ["L"])
        result.extend([n(x / MIL), n(y / MIL)])
    return result


def _graphics(view, layers, ref, pose):
    result = []
    for key in layers:
        if pose and key == "CUTOUTS":
            raise ValueError("Cutouts belong to the board")
        for item in view.layers[key]:
            if ref and item.source.split("/", 1)[0] != ref:
                continue
            for path in item.paths:
                result.append(
                    (
                        key,
                        {
                            "partitionId": "",
                            "groupId": 0,
                            "netName": "",
                            "layerId": 9 if pose or not key.endswith("_BOTTOM") else 10,
                            "width": round(item.width / MIL, 7),
                            "path": _path(path, pose),
                            "locked": False,
                            "specialColor": None,
                            "polyType": "NORMAL",
                        },
                    )
                )
    return result


@dataclass
class Drawing:
    project: Project
    uid: str
    rows: dict
    additions: list
    removals: set
    members: dict

    def preview(self):
        return {
            "schema": "easyeda-vdoc/1",
            "source": self.project.digest,
            "document": self.uid,
            "objects": self.rows,
            "added": len(self.additions),
            "removed": len(self.removals),
            "members": sorted(self.members),
        }

    def write_copy(self, dest, *, client):
        from ..native import validate_source

        health = client.doctor(native_only=True)
        if (
            health["mode"] != "HALF_OFFLINE"
            or not health["bridge"]["connected"]
            or health["bridge"].get("versionMatch") is not True
        ):
            raise ValueError("A matching HALF_OFFLINE client is required")

        def validate(path):
            candidate = Project.read(path)
            for member in self.members:
                validate_source(client, path.parent / member)
            for doc in candidate.documents[self.uid]:
                rows = {
                    a.key[2]: owned(self.uid, a.key[2], a.body) for a in doc.of("POLY")
                }
                if (
                    any(rows.get(k) != v for k, v in self.rows.items())
                    or rows.keys() & self.removals
                ):
                    raise ValueError("Drawing verification failed")
            return candidate

        return publish_copy(
            self.project.manifest, dest, self.project.digest, self.members, validate
        )


def _edit(project, uid, desired, remove):
    docs = project.documents[uid]
    doc = docs[0]
    existing = {a.key[2]: a for a in doc.atoms if a.key[2]}
    assembly_layers = {
        decode(a.key[2])[1]
        for a in doc.of("LAYER")
        if a.body.get("use")
        and not a.body.get("locked")
        and (decode(a.key[2])[1], a.body.get("layerType"))
        in ((9, "TOP_ASSEMBLY"), (10, "BOT_ASSEMBLY"))
    }
    known = {}
    for a in doc.of("POLY"):
        layer = owned(uid, a.key[2], a.body)
        if layer:
            known[a.key[2]] = layer
    if not all(
        known.get(key) == layer and layer in KEYS for key, layer in remove.items()
    ):
        raise ValueError("Missing, modified or unowned drawing")
    affected = {body["layerId"] for _, body in desired}
    affected.update(existing[key].body["layerId"] for key in remove)
    if affected - assembly_layers:
        raise ValueError("Unknown, disabled or locked assembly layer")
    wanted = {}
    added = []
    next_z = max(
        (a.body.get("zIndex") or 0 for a in doc.atoms if a.key[2] not in known),
        default=0,
    )
    ticket = max((a.header.get("ticket", 0) for a in doc.atoms), default=0)
    for layer, body in desired:
        next_z += 1
        body["zIndex"] = next_z
        key = _id(uid, layer, body)
        wanted[key] = layer
        if key in existing:
            if known.get(key) != layer:
                raise ValueError("Drawing ID collision")
            continue
        ticket += 1
        added.append(({"type": "POLY", "ticket": ticket, "id": key}, body))
    if desired and any(
        key not in wanted and layer in wanted.values() for key, layer in known.items()
    ):
        raise ValueError("Remove older drawings with their receipt first")
    changes = {}
    if added or remove:
        for replica in docs:
            member = replica.atoms[0].path
            stream = project.streams[member]
            records = stream.documents()
            records[uid] = [
                (h, b)
                for h, b in records[uid]
                if not (h["type"] == "POLY" and h["id"] in remove)
            ]
            # The final native record may have no delimiter or trailing newline.
            if len(records[uid]) < 2:
                raise ValueError("Expected a populated document")
            records[uid][-1:-1] = added
            changes[member] = patch(stream, records)
    return Drawing(project, uid, wanted, added, set(remove), changes)


def bake(project, board, view, layers, *, footprint=None):
    """Write board graphics or footprint-local art, refusing ambiguous shared instances."""
    pcb = PCB(project, board)
    uid = pcb.doc.uuid
    pose = None
    if footprint:
        (atom,) = pcb._select([footprint])
        pose = atom.body
        uid = pcb.attrs[atom.key[2]]["Footprint"].body["value"]
        uses = [
            a
            for a in pcb.doc.of("ATTR")
            if a.body["key"] == "Footprint" and a.body["value"] == uid
        ]
        if len(uses) != 1 or len(project.boards) != 1:
            raise ValueError(
                "Shared footprint requires an explicit independent definition"
            )
    if not layers or set(layers) - set(KEYS) or len(set(layers)) != len(layers):
        raise ValueError("Select distinct virtual layers")
    desired = _graphics(view, layers, footprint, pose)
    if not desired:
        raise ValueError("No drawing for the requested target")
    return _edit(project, uid, desired, {})


def clean(project, receipt, *, layers=None):
    """Remove only the unchanged assembly graphics recorded in an explicit receipt."""
    if receipt.get("schema") != "easyeda-vdoc/1" or project.digest != receipt["result"]:
        raise ValueError("Stale drawing receipt")
    if layers is not None and (not layers or set(layers) - set(KEYS)):
        raise ValueError("Invalid cleanup layers")
    uid = receipt["document"]
    if (
        not project.documents.get(uid)
        or project.documents[uid][0].kind not in {"FOOTPRINT", "PCB"}
        or project.duplicates
    ):
        raise ValueError("Unexpected document")
    selected = {
        key: layer
        for key, layer in receipt["objects"].items()
        if layers is None or layer in layers
    }
    if not selected:
        raise ValueError("No owned drawing in scope")
    return _edit(project, uid, [], selected)


def _native_graphics(text, uid, kind):
    from ..eprj3 import Stream, decode

    # Pro prepends library metadata before the actual footprint document.
    lines = text.splitlines(keepends=True)
    if kind == "FOOTPRINT" and len(lines) > 2:

        def header(index):
            raw, body = lines[index].rstrip().split("||", 1)
            return decode(raw)["type"], decode(body.removesuffix("|"))

        if header(2)[0] == "DOCHEAD":
            first, second = header(0), header(2)
            if first != second or first[0] != "DOCHEAD" or header(1)[0] != "META":
                raise ValueError("Inconsistent footprint envelope")
            text = "".join(lines[2:])
    docs = Stream.parse(text.encode()).active
    if set(docs) != {uid} or docs[uid][0].body["docType"] != kind:
        raise ValueError("Incorrect native drawing target")
    result = {}
    for a in docs[uid]:
        if a.key[1] == "POLY":
            if a.key[2] in result:
                raise ValueError("Duplicate live graphic")
            result[a.key[2]] = a.body
    return result


def verify_drawing(edit, path, client):
    """Check persisted IDs and native geometry on a separately opened copy."""
    from ..native import compare_connections, examine
    from .paths import native_path

    candidate = Project.read(path)
    doc = candidate.documents[edit.uid][0]
    fp = doc.kind == "FOOTPRINT"
    report = examine(client, path, footprint=edit.uid if fp else None)
    linked = compare_connections(report)
    if (
        report["drc"]["totalCount"]
        or linked["differences"]
        or Project.read(path).files != candidate.files
    ):
        raise ValueError("Drawing changed connectivity or failed native checks")
    live = _native_graphics(
        report["footprintSource" if fp else "source"], edit.uid, doc.kind
    )
    if edit.removals & live.keys():
        raise ValueError("Removed graphics still present in editor")
    found = set()
    for row in doc.of("POLY"):
        key = row.key[2]
        if key not in edit.rows:
            continue
        body = row.body
        check = live.get(key)
        if (
            not check
            or check["layerId"] != body["layerId"]
            or check["netName"]
            or abs(check["width"] - body["width"]) > 0.00011
        ):
            raise ValueError(f"Live drawing mismatch {key}")
        actual, expected = native_path(check["path"]), native_path(body["path"])
        if not _same_stroke(actual, expected):
            raise ValueError(f"Live drawing geometry changed {key}")
        found.add(key)
    if found != edit.rows.keys():
        raise ValueError("Missing drawing records")
    return {
        "session": report["session"],
        "verified": len(found),
        "absent": len(edit.removals),
        "drc": 0,
        "connections": linked,
    }


def _same_stroke(actual, expected):
    from .paths import Vertex

    if len(actual) != len(expected):
        return False

    def same(points):
        return all(
            abs(a.x - b.x) <= 3e-6
            and abs(a.y - b.y) <= 3e-6
            and abs(a.angle - b.angle) <= 0.00011
            for a, b in zip(actual, points, strict=True)
        )

    if same(expected):
        return True
    # Pro can reverse the contour winding of a closed character on the back.
    if expected[0][:2] != expected[-1][:2]:
        return False
    reverse = [Vertex(*expected[-1][:2])]
    reverse.extend(
        Vertex(*a[:2], -b.angle)
        for a, b in zip(expected[-2::-1], expected[:0:-1], strict=True)
    )
    return same(reverse)
