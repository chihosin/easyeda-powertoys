"""Read saved PCB geometry and plan edits to instance attributes."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
from pathlib import Path

from .eprj3 import Project, Stream, compact, decode
from .transaction import patch, publish_copy

MIL = 0.0254
IDENTITY = {
    "Designator",
    "Reference",
    "Footprint",
    "Device",
    "Symbol",
    "Unique ID",
    "Channel ID",
    "DeviceName",
    "Convert to PCB",
    "Add into BOM",
    "3D Model",
    "3D Model Title",
    "3D Model Transform",
}


def _xy(body):
    return {
        "x_mm": None if body.get("x") is None else body["x"] * MIL,
        "y_mm": None if body.get("y") is None else -body["y"] * MIL,
        "angle_deg": body.get("angle"),
    }


def _property(atom):
    b = atom.body
    return {
        "value": b["value"],
        "layer": b.get("layerId"),
        "hide": not b["valueVisible"],
        "key_visible": b["keyVisible"],
        "locked": b.get("locked"),
        "mirror": b.get("mirror"),
        "font": b.get("fontFamily"),
        **_xy(b),
        "source": atom.location(),
    }


@dataclass(frozen=True)
class AttributeEdit:
    """A scoped preview and its exact patch against immutable saved bytes."""

    manifest: Path
    baseline: str
    member: str
    _preview: str
    _data: bytes | None

    def preview(self):
        return decode(self._preview)

    def updates(self):
        if Project.read(self.manifest).digest != self.baseline:
            raise ValueError("Stale project")
        return {} if self._data is None else {self.member: self._data}

    def write_copy(self, destination, *, client):
        from .native import _require_edit_client, validate_sources

        _require_edit_client(client)

        def validate(path):
            validate_sources(client, Project.read(path))

        return publish_copy(
            self.manifest, destination, self.baseline, self.updates(), validate
        )


class PCB:
    """One explicitly selected board. All coordinates are document mm, Y down."""

    def __init__(self, project: Project, board=None):
        self.project = project
        self.board = project.board(board)
        self.doc = self.board.pcb
        self.path = self.doc.atoms[0].path
        self.attrs = defaultdict(dict)
        self.parts = {}
        self.layers = {}
        if project.duplicates:
            raise ValueError("Duplicate source record")
        for a in self.doc.of("LAYER"):
            kind, layer = decode(a.key[2])
            if (
                kind != "LAYER"
                or layer in self.layers
                or a.body.get("layerId", layer) != layer
            ):
                raise ValueError(f"Conflicting layer {a.location()}")
            self.layers[layer] = a
        for a in self.doc.of("ATTR"):
            if not a.body["parentId"]:
                continue
            attrs = self.attrs[a.body["parentId"]]
            key = a.body["key"]
            if key in attrs:
                raise ValueError(f"Ambiguous property {key}")
            attrs[key] = a
        for a in self.doc.of("COMPONENT"):
            ref = self.attrs[a.key[2]]["Designator"].body["value"]
            if not ref or ref.upper() in self.parts:
                raise ValueError(f"Missing or ambiguous designator {ref}")
            self.parts[ref.upper()] = a

    def _select(self, refs):
        if isinstance(refs, str):
            refs = [refs]
        names = {ref.upper() for ref in refs}
        if names - self.parts.keys():
            raise ValueError(f"Unknown references {sorted(names - self.parts.keys())}")
        return [a for ref, a in self.parts.items() if not names or ref in names]

    def _description(self, attrs):
        device = {}
        models = []
        for key in ("Device", "Footprint"):
            if key not in attrs or not attrs[key].body["value"]:
                continue
            doc = self.project.documents[attrs[key].body["value"]][0]
            for meta in doc.of("META"):
                fields = meta.body.get("attributes", {})
                if key == "Device":
                    device = fields
                if fields.get("3D Model"):
                    models.append(
                        {
                            "id": fields["3D Model"],
                            "title": fields.get("3D Model Title"),
                            "transform": fields.get("3D Model Transform"),
                            "source": meta.location(),
                        }
                    )
        if "3D Model" in attrs:
            models.append(
                {
                    "id": attrs["3D Model"].body["value"],
                    "source": attrs["3D Model"].location(),
                }
            )
        return device, models

    def _base(self):
        return {
            "source": "saved files",
            "live": False,
            "is_dirty": None,
            "sha256": self.project.digest,
            "board": self.board.uuid,
            "pcb": self.doc.uuid,
            "version": self.doc.atoms[0].body.get("editVersion"),
        }

    def inspect(self, *, refs=(), nets=(), layers=()):
        """Filter instances by reference and physical pads by network and layer."""
        from .design import Design

        chosen = self._select(refs)
        layers, nets = set(layers), set(nets)
        if layers - self.layers.keys():
            raise ValueError("Unknown layer")
        for name in nets:
            self.doc.net(name)
        docs = {
            uid: [(a.header, a.body) for a in copies[0].atoms]
            for uid, copies in self.project.documents.items()
            if uid == self.doc.uuid or copies[0].kind == "FOOTPRINT"
        }
        design = Design(docs)
        mapping = {tuple(decode(a.key[2])[1:]): a for a in self.doc.of("PAD_NET")}
        pads = defaultdict(list)
        definitions = {
            (uid, a.key[2]): a
            for uid, docs in self.project.documents.items()
            if docs[0].kind == "FOOTPRINT"
            for a in docs[0].of("PAD")
        }
        for pad in design.pads():
            if (nets and pad.net not in nets) or (
                layers and not layers.intersection(pad.layers)
            ):
                continue
            owner = design.parts[pad.ref][0]
            uid = self.attrs[owner]["Footprint"].body["value"]
            definition = definitions[uid, pad.local_id]
            pads[owner].append(
                {
                    "pad": pad.local_id,
                    "pin": pad.pin,
                    "net": pad.net,
                    "layers": list(pad.layers),
                    "x_mm": pad.center[0],
                    "y_mm": pad.center[1],
                    "source": mapping[owner, pad.pin, pad.local_id].location(),
                    "definition": definition.location(),
                    "plated": pad.plated,
                    "hole": None
                    if pad.hole.is_empty
                    else {
                        "kind": definition.body["hole"]["holeType"],
                        "bounds_mm": list(pad.hole.bounds),
                    },
                    "lands": [
                        {"layer": l, "bounds_mm": list(pad.land(l).bounds)}
                        for l in pad.layers
                    ],
                }
            )
        footprints = []
        for a in chosen:
            owner = a.key[2]
            if (nets or layers) and not pads[owner]:
                continue
            attrs = self.attrs[owner]
            props = {k: _property(v) for k, v in attrs.items()}
            device, models = self._description(attrs)
            footprints.append(
                {
                    "reference": props["Designator"]["value"],
                    "uuid": owner,
                    "value": props.get("Value", {}).get("value", device.get("Value")),
                    "footprint": props["Footprint"]["value"],
                    "side": "bottom" if a.body["layerId"] == 2 else "top",
                    "layer": a.body["layerId"],
                    **_xy(a.body),
                    "locked": a.body["locked"],
                    "properties": props,
                    "models": models,
                    "source": a.location(),
                    "pad_count": len(pads[owner]),
                    "pads": pads[owner],
                }
            )
        origin = self.doc.of("CANVAS")
        objects = []
        pours = {a.key[2]: a.body for a in self.doc.of("POUR")}
        for a in self.doc.atoms:
            kind = a.key[1]
            if kind not in {
                "LINE",
                "ARC",
                "VIA",
                "REGION",
                "FILL",
                "POLY",
                "STRING",
                "POUR",
                "POURED",
                "PAD",
            }:
                continue
            if kind == "POURED" and decode(a.key[2])[1] not in pours:
                continue
            b = pours[decode(a.key[2])[1]] if kind == "POURED" else a.body
            if kind == "VIA":
                from .stackup import through_span

                levels = list(through_span(b, design.layers, a.key[2]))
            else:
                levels = [b["layerId"]]
            if (layers and not layers.intersection(levels)) or (
                nets and b.get("netName") not in nets
            ):
                continue
            objects.append(
                {
                    "source": a.location(),
                    "layers": levels,
                    "net": b.get("netName"),
                    "native": a.body
                    if kind != "POURED"
                    else {"fill_count": len(a.body["pourFill"])},
                }
            )
        return {
            **self._base(),
            "coordinates": "document mm, Y down, angles CCW. Native geometry in mil.",
            "canvas": origin[0].body if origin else None,
            "footprint_count": len(footprints),
            "footprints": footprints,
            "layers": [
                {
                    "ordinal": k,
                    "name": a.body["layerName"],
                    "type": a.body["layerType"],
                    "enabled": a.body["use"],
                    "source": a.location(),
                }
                for k, a in self.layers.items()
                if not layers or k in layers
            ],
            "nets": [
                {"name": decode(a.key[2])[1], "source": a.location()}
                for a in self.doc.of("NET")
                if not nets or decode(a.key[2])[1] in nets
            ],
            "objects": objects,
        }

    def rules(self, *, net=None, peer=None, regions=()):
        from .pcb_rules import inspect_rules

        return {**self._base(), **inspect_rules(self.doc, net, peer, regions)}

    def compare_rules(
        self, other, *, baseline, final, approvals=(), native_checks=(), region_sets=()
    ):
        """Compare pinned saved rule revisions with explicitly scoped approvals."""
        from .pcb_rules import compare_rules

        return compare_rules(
            self,
            other,
            baseline=baseline,
            final=final,
            approvals=approvals,
            native_checks=native_checks,
            region_sets=region_sets,
        )

    def _editable(self, refs, digest):
        if not refs or self.project.digest != digest:
            raise ValueError(
                "Explicit references and the original project digest required"
            )
        if self.project.board().pcb is not self.doc:
            raise ValueError("Only single-board edits are supported")
        refs = list(refs) if not isinstance(refs, str) else [refs]
        if not refs:
            raise ValueError("Empty selection")
        chosen = self._select(refs)
        for part in chosen:
            self._unlocked(part)
        return chosen

    def _unlocked(self, atom):
        layer = self.layers.get(atom.body.get("layerId"))
        if atom.body.get("locked") is not False or (layer and layer.body.get("locked")):
            raise ValueError(f"Locked target {atom.location()}")

    def place_silk(self, refs, *, expected_digest, offset_mm=(0, 0), angle=None):
        dx, dy = offset_mm
        if not all(
            type(n) in (float, int) and isfinite(n)
            for n in (dx, dy, angle if angle is not None else 0)
        ):
            raise ValueError("Invalid displacement or angle")
        changes = []
        for part in self._editable(refs, expected_digest):
            a = self.attrs[part.key[2]]["Designator"]
            self._unlocked(a)
            b = a.body
            if not b["valueVisible"] or b["layerId"] not in (3, 4):
                raise ValueError(f"Expected visible silk {a.location()}")
            new = dict(b)
            if dx:
                new["x"] += dx / MIL
            if dy:
                new["y"] -= dy / MIL
            if angle is not None and angle % 360 != b["angle"] % 360:
                new["angle"] = angle % 360
            if new != b:
                changes.append((a, new))
        return self._edit(changes)

    def props(
        self,
        refs,
        *,
        expected_digest,
        set_props=None,
        delete=(),
        show=(),
        hide=(),
        expected=None,
    ):
        """Set, delete or toggle saved instance attributes without editing library records."""
        return self._edit(
            self._property_changes(
                refs,
                expected_digest=expected_digest,
                set_props=set_props,
                delete=delete,
                show=show,
                hide=hide,
                expected=expected,
            )
        )

    def _property_changes(
        self,
        refs,
        *,
        expected_digest,
        set_props=None,
        delete=(),
        show=(),
        hide=(),
        expected=None,
    ):
        values, expected = dict(set_props or {}), dict(expected or {})
        delete, show, hide = set(delete), set(show), set(hide)
        touched = delete | show | hide | values.keys()
        if (
            not touched
            or show & hide
            or delete & (show | hide | values.keys())
            or expected.keys() - touched
            or ((delete | values.keys()) & IDENTITY)
            or delete & {"Value", "Name", "Datasheet"}
        ):
            raise ValueError("Conflicting or protected property operation")
        if any(not k.strip() for k in touched) or any(
            not isinstance(v, str) for v in values.values()
        ):
            raise ValueError("Expected property names and string values")
        changes = []
        for part in self._editable(refs, expected_digest):
            attrs = self.attrs[part.key[2]]
            for key in sorted(touched):
                a = attrs.get(key)
                old = a.body if a else None
                if key in expected and (old["value"] if old else None) != expected[key]:
                    raise ValueError(f"Stale property {key}")
                if a:
                    self._unlocked(a)
                    new = dict(old)
                elif key in values:
                    template = attrs["Designator"]
                    self._unlocked(template)
                    new = dict(
                        template.body,
                        key=key,
                        keyVisible=False,
                        valueVisible=False,
                        x=part.body["x"],
                        y=part.body["y"],
                    )
                else:
                    raise ValueError(f"Unknown property {key}")
                if key in values:
                    new["value"] = values[key]
                if key in show or key in hide:
                    if new["layerId"] not in (3, 4):
                        raise ValueError("Only silk visibility can be edited")
                    new["valueVisible"] = key in show
                    if key in hide:
                        new["keyVisible"] = False
                    elif new.get("x") is None or new.get("y") is None:
                        new.update(x=part.body["x"], y=part.body["y"])
                if key in delete:
                    new = None
                if new != old:
                    changes.append((a, new))
        return changes

    def _edit(self, changes):
        stream = self.project.streams[self.path]
        raw = stream.encode()
        if sha256(raw).hexdigest() != self.project.files[self.path]:
            raise ValueError("Changed input stream")
        docs = Stream.parse(raw).documents()
        if compact(docs) != compact(stream.documents()):
            raise ValueError("Modified in-memory project")
        records = docs[self.doc.uuid]
        ticket = max(a.header.get("ticket", 0) for a in stream.atoms)
        ids = {a.key[2] for a in stream.atoms}
        actions = []
        for a, new in changes:
            old = a.body if a else None
            body = new or old
            owner = body["parentId"]
            if a:
                address = a.location()
                (index,) = [i for i, (h, _) in enumerate(records) if h == a.header]
                if new is None:
                    del records[index]
                else:
                    records[index] = a.header, new
            else:
                ticket += 1
                uid = (
                    owner
                    + sha256(compact([owner, body["key"]]).encode()).hexdigest()[:16]
                )
                if uid in ids:
                    raise ValueError("Generated attribute ID collision")
                ids.add(uid)
                records.append(({"type": "ATTR", "ticket": ticket, "id": uid}, new))
                address = {
                    "path": self.path,
                    "document": self.doc.uuid,
                    "type": "ATTR",
                    "id": uid,
                }
            fields = [k for k in body if not old or not new or new[k] != old[k]]
            actions.append(
                {
                    **address,
                    "ref": self.attrs[owner]["Designator"].body["value"],
                    "property": body["key"],
                    "expected": {k: old[k] for k in fields} if old else None,
                    "value": {k: new[k] for k in fields} if new else None,
                }
            )
        preview = compact(
            {
                "baseline": self.project.digest,
                "actions": actions,
                "status": "planned" if actions else "no_changes",
            }
        )
        return AttributeEdit(
            self.project.manifest,
            self.project.digest,
            self.path,
            preview,
            patch(stream, docs) if actions else None,
        )


def verify_refill(before: Project, final: Project, saved: dict, reopened: dict):
    """Check two Pro sessions against the closed folder and protect unrelated records."""
    pcb = final.board().pcb
    uid = pcb.uuid
    member = pcb.atoms[0].path
    if before.board().pcb.uuid != uid or before.files.keys() != final.files.keys():
        raise ValueError("Changed PCB or project members")
    if any(
        before.files[k] != final.files[k]
        for k in before.files
        if k not in (member, final.manifest.name)
    ):
        raise ValueError("Pro changed a protected project member")

    def protected(project):
        manifest = decode(project.manifest.read_text(encoding="utf-8-sig"))
        for field in ("version", "updateTime"):
            manifest["profile"]["pcbs"][uid].pop(field, None)
        rows = []
        for atom in project.streams[member].atoms:
            if atom.uuid == uid and atom.key[1] == "POURED":
                continue
            if atom.uuid == uid and atom.key[1] == "DOCHEAD":
                body = {
                    k: v
                    for k, v in atom.body.items()
                    if k not in ("client", "version", "updateTime")
                }
                rows.append(compact([atom.header, body]))
            else:
                rows.append(project.streams[member].lines[atom.line - 1])
        return compact(manifest), rows

    if protected(before) != protected(final):
        raise ValueError("Pro changed records outside the refill scope")
    return verify_reopen(final, saved, reopened)


def verify_reopen(final: Project, saved: dict, reopened: dict):
    """Compare both native readings to disk. Use verify_refill for pre-save scope."""
    from .copper import reopen_delta
    from .design import Design
    from .layout_copper import _matches_contours

    pcb = final.board().pcb
    member = pcb.atoms[0].path
    design = Design(final.streams[member].documents())
    if any(not isinstance(r, dict) or "ruleSet" not in r for r in (saved, reopened)):
        raise ValueError(
            "Expected raw repour and reopen reports. Use the verified native-check receipt's report field"
        )
    delta = reopen_delta(design, saved, reopened)
    if saved["ruleSet"] != reopened["ruleSet"]:
        raise ValueError("Changed ruleSet on reopen")
    if delta["changed"]:
        reason = (
            " (DRC order or display index only)"
            if delta["violations"]["reordered_only"]
            else ""
        )
        raise ValueError(f"Changed on reopen {delta['changed']}{reason}")
    native = {p["PourPrimitiveId"]: p["fills"] for p in reopened["copper"]}
    first = {p["PourPrimitiveId"]: p["fills"] for p in saved["copper"]}
    disk = {decode(a.key[2])[1]: a.body["pourFill"] for a in pcb.of("POURED")}
    if first.keys() != native.keys() or disk.keys() != native.keys():
        raise ValueError("Mismatched pour identities")
    for key, fills in native.items():
        for old, current, stored in zip(first[key], fills, disk[key], strict=True):
            if (
                old["fill"] != current["fill"]
                or current["fill"] != stored["fill"]
                or old["width"] != current["width"]
                or current["width"] != stored["strokeWidth"]
                or not _matches_contours(old["path"], current["path"], {})
                or not _matches_contours(stored["path"], current["path"], {})
            ):
                raise ValueError(f"Changed contour for {key}")
    return delta
