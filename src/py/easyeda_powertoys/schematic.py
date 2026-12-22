"""Saved EPRJ3 sheet occurrences. Addresses follow Pro's TInstanceDocUuid."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from enum import IntEnum

from .eprj3 import Atom, Document, Project


class SymbolKind(IntEnum):
    PART = 2
    BLOCK = 17
    FLAG = 18
    PORT = 19
    FRAME = 20
    GRAPHIC = 21
    SHORT = 22


def attributes(doc: Document) -> dict[str, dict[str, Atom]]:
    by_owner = defaultdict(dict)
    for row in doc.of("ATTR"):
        owner, key = row.body["parentId"], row.body["key"]
        if key in ("NET", "_NETLABEL_"):
            continue
        if key in by_owner[owner]:
            raise ValueError(f"Ambiguous attribute {key} at {row.location()}")
        by_owner[owner][key] = row
    return by_owner


def value(attrs, name, default=None):
    row = attrs.get(name)
    return default if row is None else row.body.get("value")


@dataclass
class Component:
    record: Atom
    attrs: dict[str, Atom]
    symbol: Document
    kind: SymbolKind
    part: str

    @property
    def uid(self):
        return value(self.attrs, "Unique ID") or self.record.body.get("attrs", {}).get(
            "Unique ID"
        )

    @property
    def ref(self):
        return value(self.attrs, "Designator")

    @property
    def pins(self):
        return [
            p
            for p in self.symbol.of("PIN")
            if p.body.get("partId", self.part) == self.part
        ]


@dataclass
class Page:
    path: str
    document: Document
    overlay: Document | None
    attrs: dict[str, dict[str, Atom]]
    components: dict[str, Component]

    @property
    def parent(self):
        return self.path.rsplit("_$", 1)[0].rsplit("~", 1) if "~" in self.path else None

    @property
    def scope(self):
        return self.path.rsplit("_$", 1)[0]


def _page(project, path, sheet, overlay):
    attrs = attributes(sheet)
    if overlay:
        for owner, rows in attributes(overlay).items():
            attrs[owner].update(rows)
    components = {}
    for row in sheet.of("COMPONENT"):
        owner = row.key[2]
        props = attrs[owner]
        uid = value(props, "Symbol")
        if (
            not uid
            or uid not in project.documents
            or project.documents[uid][0].kind != "SYMBOL"
        ):
            raise ValueError(f"Missing symbol at {row.location()}")
        copies = project.documents[uid]
        symbol = next((d for d in copies if d.atoms[0].path == row.path), copies[0])
        (meta,) = symbol.of("META")
        kind = SymbolKind(meta.body["docType"])
        parts = [a.key[2] for a in symbol.of("PART")]
        part = row.body.get("partId")
        if not part and len(parts) == 1:
            part = parts[0]
        if not owner or owner in components or part not in parts:
            raise ValueError(f"Invalid component or part {part} at {row.location()}")
        components[owner] = Component(row, props, symbol, kind, part)
    return Page(path, sheet, overlay, attrs, components)


def _block_templates(project):
    result = {}
    for filename, stream in project.streams.items():
        if not filename.endswith(".ecfg"):
            continue
        owners = [
            uid
            for uid, rows in stream.active.items()
            if rows[0].body["docType"] == "SCH"
        ]
        for uid, rows in stream.active.items():
            symbol = Document(rows)
            if symbol.kind != "SYMBOL" or not any(
                a.body["docType"] == SymbolKind.BLOCK for a in symbol.of("META")
            ):
                continue
            if len(owners) != 1 or uid in result:
                raise ValueError(f"Ambiguous block ownership {uid} in {filename}")
            result[uid] = owners[0]
    return result


def _pages(project, board):
    sheets = project.profile["sheets"]
    schematics = project.profile["schematics"]
    templates = _block_templates(project)
    overlays = {}
    children = defaultdict(set)
    nested = set()
    for uid, copies in project.documents.items():
        if copies[0].kind != "INSTANCE":
            continue
        root, *steps = uid.split("_$")
        if root not in schematics or not steps or "~" in steps[-1]:
            raise ValueError(f"Malformed instance path {uid}")
        if schematics[root]["board"] != board.uuid:
            continue
        if len(copies) != 1 or any(
            a.key[1] not in ("DOCHEAD", "META", "ATTR") for a in copies[0].atoms
        ):
            raise ValueError(f"Unsupported instance overlay {uid}")
        overlays[uid] = copies[0]
        for i, step in enumerate(steps):
            page = step.split("~")[0]
            if page not in sheets or (i < len(steps) - 1 and step.count("~") != 1):
                raise ValueError(f"Unknown instance page {uid}")
            if i == 0 and sheets[page]["schematic_uuid"] != root:
                raise ValueError(f"Wrong instance root {uid}")
            if i:
                nested.add(page)
                children["_$".join([root, *steps[:i]])].add(page)
    pages = {}

    def visit(path, sheet, ancestors):
        if sheet.uuid in ancestors:
            raise ValueError(f"Recursive block {path}")
        page = _page(project, path, sheet, overlays.get(path))
        pages[path] = page
        allowed = {
            f"{path}~{k}"
            for k, c in page.components.items()
            if c.kind == SymbolKind.BLOCK
        }
        unknown = {q for q in children if q.rsplit("~", 1)[0] == path} - allowed
        if unknown:
            raise ValueError(f"Missing block occurrence {sorted(unknown)}")
        for key, comp in page.components.items():
            if comp.kind != SymbolKind.BLOCK:
                continue
            prefix = f"{path}~{key}"
            child = templates.get(comp.symbol.uuid)
            targets = children[prefix]
            if child:
                owned = {k for k, v in sheets.items() if v["schematic_uuid"] == child}
                if targets - owned:
                    raise ValueError(f"Wrong child schematic {prefix}")
                targets = owned
            if not targets:
                raise ValueError(
                    f"Block lacks instance evidence at {comp.record.location()}"
                )
            for target in sorted(targets):
                visit(
                    f"{prefix}_${target}",
                    project.documents[target][0],
                    ancestors | {sheet.uuid},
                )

    for sheet in sorted(board.sheets, key=lambda s: s.uuid):
        root = sheets[sheet.uuid]["schematic_uuid"]
        if sheet.uuid not in nested:
            visit(f"{root}_${sheet.uuid}", sheet, set())
    if set(overlays) - set(pages):
        raise ValueError(
            f"Missing block occurrence {sorted(set(overlays) - set(pages))}"
        )
    if not pages:
        raise ValueError("No root sheet found")
    return pages


_TOKEN = re.compile(r"\$\{([^{}]+)\}")


class Schematic:
    def __init__(self, project: Project, board: str | None = None):
        if project.duplicates:
            raise ValueError(f"Duplicate source record {project.duplicates[0]}")
        self.project = project
        self.board = project.board(board)
        if not self.board.sheets:
            raise ValueError(f"No sheets on board {self.board.uuid}")
        self.pages = _pages(project, self.board)

    def graph(self, *, include_pcb: bool = True) -> dict:
        from .schematic_graph import compile_graph

        return compile_graph(self, include_pcb=include_pcb)

    def edit(self, *, expected_digest: str):
        from .schematic_edit import SchematicEdit

        return SchematicEdit(self, expected_digest)

    def variables(self, instance: str | None = None) -> dict:
        paths = [instance] if instance else self.pages.keys()
        return {
            "baseline": self.project.digest,
            "board": self.board.uuid,
            "instances": [self._variables(self.pages[path]) for path in paths],
        }

    def _variables(self, page: Page) -> dict:
        project = self.project
        info = project.profile["sheets"][page.document.uuid]
        sch = project.profile["schematics"][info["schematic_uuid"]]
        values = {}
        for key, text, section in (
            ("@Project Name", project.manifest.stem, "filename"),
            ("@Schematic Name", sch.get("name"), "schematics"),
            ("@Board Name", self.board.title, "boards"),
            ("@Page No", info.get("zIndex"), "sheets"),
            ("@Page Name", info.get("title"), "sheets"),
        ):
            if text is not None:
                values[key] = {
                    "value": str(text),
                    "source": {"path": project.manifest.name, "section": section},
                }
        for owner, rows in page.attrs.items():
            comp = page.components.get(owner)
            for key, row in rows.items():
                if (
                    (comp and comp.kind == SymbolKind.FRAME) or owner in ("", "$$root")
                ) and (key.startswith("@") or key in TITLE_FIELDS):
                    values[key] = {
                        "value": row.body.get("value"),
                        "source": row.location(),
                    }

        texts = []
        for row in page.document.of("TEXT"):
            result = _resolve_text(row, values)
            if result:
                texts.append(result)
        return {"instance": page.path, "definitions": values, "texts": texts}


def _resolve_text(row, values):
    text = row.body["value"]
    used = {}
    missing = set()

    def resolve(key, stack=()):
        lookup = key if key in values else "@" + key
        if lookup in stack or lookup not in values or values[lookup]["value"] is None:
            missing.add(key)
            return "${" + key + "}"
        used[lookup] = values[lookup]["source"]
        return _TOKEN.sub(
            lambda m: resolve(m[1], (*stack, lookup)), str(values[lookup]["value"])
        )

    result = (
        resolve(text)
        if text.startswith("@")
        else _TOKEN.sub(lambda m: resolve(m[1]), text)
    )
    if used or missing:
        return {
            "text": text,
            "resolved": result,
            "source": row.location(),
            "definitions": used,
            "unresolved": sorted(missing),
        }
    return None


TITLE_FIELDS = frozenset(
    (
        "Title",
        "Rev",
        "Revision",
        "CompanyName",
        "Comp",
        "Date",
        "SheetNumber",
        "SheetTotal",
        "DocumentNumber",
        "DrawnBy",
        "CheckedBy",
        "ApprovedBy",
        "File",
        "Sheet",
        "Size",
        "Id",
        "Type",
        "Comment1",
        "Comment2",
        "Comment3",
        "Comment4",
    )
)
