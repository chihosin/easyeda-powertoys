"""Instance-qualified schematic attribute changes on a closed project copy."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from copy import copy, deepcopy
from dataclasses import replace

from .eprj3 import Atom, Project, compact
from .schematic import TITLE_FIELDS, Schematic, SymbolKind, _block_templates
from .schematic_graph import connection_key
from .transaction import patch, publish_copy

_PROTECTED = {
    "Symbol",
    "Reference",
    "DNP",
    "Sheetname",
    "Sheetfile",
    "Sheet name",
    "Sheet file",
    "Footprint",
    "Device",
    "Designator",
    "Unique ID",
    "NET",
    "Global Net Name",
    "NO_CONNECT",
    "_NETLABEL_",
    "Reuse Block",
    "Group ID",
    "Channel ID",
    "Batch Reuse",
    "Convert to PCB",
    "Add into BOM",
    "Multi-Part Group",
}


def _attribute_id(document, owner, key):
    return hashlib.sha256(compact([document, owner, key]).encode()).hexdigest()[:16]


class SchematicEdit:
    def __init__(self, schematic: Schematic, baseline: str):
        if baseline != schematic.project.digest:
            raise ValueError("Stale project")
        self._schematic = schematic
        self._shared = {
            owner
            for symbol, owner in _block_templates(schematic.project).items()
            if schematic.project.users.get(symbol)
        }
        self._baseline = baseline
        self._actions = {}
        self.model = schematic

    def preview(self):
        return {
            "baseline": self._baseline,
            "actions": deepcopy(list(self._actions.values())),
        }

    def properties(
        self,
        refs,
        *,
        instance=None,
        values=None,
        visible=None,
        delete=(),
        expected=None,
    ):
        refs = set(refs)
        if not refs:
            raise ValueError("Select one or more designators")
        pages = self._schematic.pages
        targets = []
        for ref in sorted(refs):
            matches = [
                (page, comp)
                for page in pages.values()
                if not instance or page.path == instance
                for comp in page.components.values()
                if comp.kind == SymbolKind.PART and comp.ref == ref
            ]
            if len(matches) != 1:
                raise ValueError(
                    f"Missing or ambiguous designator {ref} on {instance or 'board'}"
                )
            targets.extend(matches)
        self._plan(targets, values or {}, visible or {}, set(delete), expected or {})

    def variables(self, *, instance=None, values=None, delete=(), titles=None):
        pages = self._schematic.pages
        targets = []
        for path in [instance] if instance else pages:
            frames = [
                c for c in pages[path].components.values() if c.kind == SymbolKind.FRAME
            ]
            if len(frames) != 1:
                raise ValueError(f"Expected one title block on {path}")
            targets.append((pages[path], frames[0]))
        fields = {f"@{k.removeprefix('@')}": v for k, v in (values or {}).items()}
        if set(titles or {}) - TITLE_FIELDS:
            raise ValueError("Unsupported title field")
        fields.update(titles or {})
        self._plan(targets, fields, {}, {"@" + k.removeprefix("@") for k in delete}, {})

    def _candidate(self, instance, owner, *, values=None, visible=None, delete=()):
        """Return an independent candidate. Repeated edits fold into the saved row."""
        page = self._schematic.pages[instance]
        comp = page.components[owner]
        target = page.overlay or page.document
        candidate = copy(self)
        candidate._actions = self._actions.copy()
        values, visible, delete = dict(values or {}), dict(visible or {}), set(delete)
        for key in set(values) | set(visible) | delete:
            prior = candidate._actions.pop((target.uuid, owner, key), None)
            if not prior or key in delete:
                continue
            if "value" in prior["set"]:
                values.setdefault(key, prior["set"]["value"])
            if "valueVisible" in prior["set"]:
                visible.setdefault(key, prior["set"]["valueVisible"])
        candidate._plan([(page, comp)], values, visible, delete, {})
        candidate.model = candidate._projected()
        return candidate

    def _projected(self):
        """Share untouched documents, replacing only page and placement field maps."""
        model = copy(self._schematic)
        model.pages = self._schematic.pages.copy()
        for (uid, owner, key), action in self._actions.items():
            path = action["instance"]
            page = model.pages[path]
            if page is self._schematic.pages[path]:
                page = replace(
                    page, attrs=page.attrs.copy(), components=page.components.copy()
                )
                model.pages[path] = page
            comp = page.components[owner]
            attrs = comp.attrs.copy()
            row = attrs.get(key)
            if action["delete"]:
                del attrs[key]
            elif row and row.uuid == uid:
                attrs[key] = replace(row, body={**row.body, **action["set"]})
            else:
                target = page.overlay or page.document
                body = (
                    dict(row.body)
                    if row
                    else {"parentId": owner, "key": key, "valueVisible": False}
                )
                attrs[key] = Atom(
                    target.atoms[0].path,
                    uid,
                    0,
                    {"type": "ATTR", "id": _attribute_id(uid, owner, key)},
                    {**body, **action["set"]},
                )
            page.attrs[owner] = attrs
            page.components[owner] = replace(comp, attrs=attrs)
        return model

    def _plan(self, targets, values, visible, delete, expected):
        fields = set(values) | set(visible) | delete
        if (
            fields & _PROTECTED
            or set(expected) - fields
            or delete & (set(values) | set(visible) | {"Name", "Value", "Datasheet"})
        ):
            raise ValueError("Conflicting or protected property")
        if (
            not fields
            or any(not isinstance(k, str) or not k.strip() or k == "@" for k in fields)
            or any(not isinstance(v, str) for v in values.values())
            or any(type(v) is not bool for v in visible.values())
        ):
            raise ValueError("Invalid schematic change")
        actions = {}
        for page, comp in targets:
            if comp.record.body.get("locked"):
                raise ValueError(f"Locked component at {comp.record.location()}")
            for key in sorted(fields):
                row = comp.attrs.get(key)
                if row and row.body.get("locked"):
                    raise ValueError(f"Locked property at {row.location()}")
                old = row.body.get("value") if row else None
                if key in expected and (not row or old != expected[key]):
                    raise ValueError(f"Stale {key} at {comp.record.location()}")
                if key in delete and not row:
                    continue
                if key not in values and not row:
                    raise ValueError(f"Missing property {key}")
                modified = {}
                if key in values and (not row or old != values[key]):
                    modified["value"] = values[key]
                if key in visible and (
                    not row or row.body.get("valueVisible") is not visible[key]
                ):
                    modified["valueVisible"] = visible[key]
                if not modified and key not in delete:
                    continue
                target = page.overlay or page.document
                if (
                    key in delete
                    and page.overlay
                    and any(
                        attr.body["parentId"] == comp.record.key[2]
                        and attr.body["key"] == key
                        for attr in page.document.of("ATTR")
                    )
                ):
                    raise ValueError(
                        "Cannot delete an inherited property on one instance"
                    )
                if row and row.uuid != target.uuid:
                    if key in delete:
                        raise ValueError(
                            "Cannot delete an inherited property on one instance"
                        )
                    if row.uuid != page.document.uuid:
                        raise ValueError("Wrong instance attribute")
                elif not page.overlay and (
                    page.parent
                    or self._schematic.project.profile["sheets"][page.document.uuid][
                        "schematic_uuid"
                    ]
                    in self._shared
                ):
                    raise ValueError("Shared template needs an instance overlay")
                address = target.uuid, comp.record.key[2], key
                if address in actions or address in self._actions:
                    raise ValueError("Duplicate property change")
                actions[address] = {
                    "instance": page.path,
                    "owner": comp.record.location(),
                    "key": key,
                    "source": row.location() if row else None,
                    "document": target.uuid,
                    "expected": old,
                    "delete": key in delete,
                    "expected_visible": row.body.get("valueVisible") if row else None,
                    "set": modified,
                }
        self._actions.update(actions)

    def updates(self):
        project = Project.read(self._schematic.project.manifest)
        if project.digest != self._baseline:
            raise ValueError("Stale project")
        fresh = Schematic(project, self._schematic.board.uuid)
        changes = defaultdict(list)
        for (uid, owner, key), action in self._actions.items():
            page = fresh.pages[action["instance"]]
            target = page.overlay or page.document
            comp = page.components[owner]
            row = comp.attrs.get(key)
            if (
                uid != target.uuid
                or comp.record.location() != action["owner"]
                or (row.location() if row else None) != action["source"]
                or (row.body.get("value") if row else None) != action["expected"]
                or (row.body.get("valueVisible") if row else None)
                != action["expected_visible"]
            ):
                raise ValueError("Changed attribute target")
            changes[target.atoms[0].path].append((target, comp, row, action))
        result = {}
        for path, operations in changes.items():
            stream = project.streams[path]
            docs = stream.documents()
            by_line = {
                atom.line: record
                for uid, rows in stream.active.items()
                for atom, record in zip(rows, docs[uid], strict=True)
                if atom.key[1] == "ATTR"
            }
            for target, comp, row, action in operations:
                doc = docs[target.uuid]
                if row and row.uuid == target.uuid:
                    if action["delete"]:
                        doc.remove(by_line[row.line])
                    else:
                        by_line[row.line][1].update(action["set"])
                else:
                    key = action["key"]
                    owner = comp.record.key[2]
                    identity = _attribute_id(target.uuid, owner, key)
                    if any(h.get("id") == identity for h, _ in doc):
                        raise ValueError("New attribute ID collision")
                    body = (
                        dict(row.body)
                        if row
                        else {
                            "parentId": owner,
                            "key": key,
                            "keyVisible": False,
                            "valueVisible": False,
                            "x": None,
                            "y": None,
                            "rotation": 0,
                            "yAxisDirection": "up",
                            "zIndex": 1
                            + max((b.get("zIndex") or 0 for h, b in doc), default=0),
                            "color": None,
                            "fontFamily": None,
                            "fontSize": None,
                            "fillColor": None,
                            "align": None,
                            "italic": None,
                            "underline": None,
                            "fontWeight": None,
                        }
                    )
                    body.update(action["set"])
                    doc.append(
                        (
                            {
                                "type": "ATTR",
                                "id": identity,
                                "ticket": comp.record.header.get("ticket", 1),
                            },
                            body,
                        )
                    )
            result[path] = patch(stream, docs)
        return result

    def write_copy(self, destination, *, client):
        from .native import validate_source

        board = self._schematic.board.uuid
        original = Project.read(self._schematic.project.manifest)
        before = connection_key(Schematic(original, board).graph())

        def validate(path):
            result = Project.read(path)
            for file in result.streams:
                validate_source(client, path.parent / file)
            after = Schematic(result, board)
            if connection_key(after.graph()) != before:
                raise ValueError("Schematic connections changed")
            for (_, owner, key), action in self._actions.items():
                row = after.pages[action["instance"]].components[owner].attrs.get(key)
                if action["delete"] != (row is None) or any(
                    row.body.get(k) != v for k, v in action["set"].items()
                ):
                    raise ValueError("Read-back property differs")

        return publish_copy(
            original.manifest, destination, self._baseline, self.updates(), validate
        )
