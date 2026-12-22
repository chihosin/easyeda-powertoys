"""Saved folder projects. Source addresses and digests always refer to disk bytes."""

from __future__ import annotations

import hashlib
import json
import marshal
import math
import re
import zlib
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

Record = tuple[dict[str, Any], dict[str, Any]]
Documents = dict[str, list[Record]]


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate key {key}")
        result[key] = value
    return result


def _decoder_options(hook):
    def invalid(token):
        raise ValueError(f"Invalid number {token}")

    def finite(token):
        number = float(token)
        return number if math.isfinite(number) else invalid(token)

    return {"object_pairs_hook": hook, "parse_constant": invalid, "parse_float": finite}


def decode(text):
    return json.loads(text, **_decoder_options(_unique))


def _stream_decoder():
    # JSONDecoder forgets field names between records. Pool immutable strings
    # within a stream. Each record keeps independent mutable containers.
    strings = {}

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate key {key}")
            if isinstance(value, str) and len(value) < 256:
                value = strings.setdefault(value, value)
            result[strings.setdefault(key, key)] = value
        return result

    return json.JSONDecoder(**_decoder_options(unique))


@dataclass(frozen=True, slots=True)
class Atom:
    path: str
    uuid: str
    line: int
    header: dict
    body: dict | None

    @property
    def key(self):
        return self.uuid, self.header["type"], self.header.get("id")

    def location(self):
        return {
            "path": self.path,
            "document": self.uuid,
            "line": self.line,
            "type": self.key[1],
            "id": self.key[2],
        }


@dataclass
class Stream:
    lines: list[bytes]
    atoms: list[Atom]
    active: dict[str, list[Atom]]

    @classmethod
    def parse(cls, raw: bytes, path="<source>"):
        # Libraries repeat byte-identical layer declarations thousands of times.
        # Share only immutable bytes. Preserve every line index and terminator.
        saved = {}
        lines = [saved.setdefault(line, line) for line in raw.splitlines(keepends=True)]
        del saved
        atoms = []
        active = {}
        uid = None
        decoder = _stream_decoder()
        for number, line in enumerate(lines, 1):
            try:
                text = line.decode("utf-8-sig" if number == 1 else "utf-8").strip()
                if not text:
                    continue
                header, pos = decoder.raw_decode(text)
                if text[pos : pos + 2] != "||":
                    raise ValueError("Missing delimiter")
                kind = header["type"]
                if not isinstance(kind, str) or not isinstance(
                    header.get("id", ""), str
                ):
                    raise TypeError("Invalid record type or id")
                value = text[pos + 2 :].removesuffix("|")
                body = decoder.decode(value) if value else None
                if value and not isinstance(body, dict):
                    raise ValueError("Expected object")
                if kind == "DOCHEAD":
                    uid = body["uuid"]
                    if not isinstance(uid, str) or not uid or uid in active:
                        raise ValueError("Duplicate or missing document ID")
                    active[uid] = []
                if not uid:
                    raise ValueError("Missing DOCHEAD")
                atom = Atom(str(path), uid, number, header, body)
                atoms.append(atom)
                if body is None:
                    if "id" not in header:
                        raise ValueError("Deletion without ID")
                    active[uid] = [a for a in active[uid] if a.key != atom.key]
                else:
                    active[uid].append(atom)
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError(f"{path}:{number} [{uid}]: {exc}") from exc
        if not active:
            raise ValueError(f"{path}: Empty source")
        return cls(lines, atoms, active)

    def documents(self) -> Documents:
        """Return detached editable records, including nested and unknown fields."""
        return deepcopy(
            {
                uid: [(a.header, a.body) for a in rows]
                for uid, rows in self.active.items()
            }
        )

    def encode(self):
        return b"".join(self.lines)


def tree_inventory(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Unsafe project root {root}")
    result = {}
    folders = set()
    for p in sorted(root.rglob("*")):
        if "\\" in p.name or p.is_symlink() or not (p.is_dir() or p.is_file()):
            raise ValueError(f"Unsafe project member {p}")
        if p.is_dir():
            folders.add(p.relative_to(root))
        else:
            if p.stat().st_nlink != 1:
                raise ValueError(f"Linked project member {p}")
            result[p.relative_to(root).as_posix()] = hashlib.sha256(
                p.read_bytes()
            ).hexdigest()
    return result, folders


def inventory(root):
    return tree_inventory(root)[0]


def digest(files):
    return hashlib.sha256(compact(sorted(files.items())).encode()).hexdigest()


@dataclass
class Document:
    atoms: list[Atom]

    @property
    def uuid(self):
        return self.atoms[0].uuid

    @property
    def kind(self):
        return self.atoms[0].body.get("docType")

    def of(self, kind):
        return [a for a in self.atoms if a.key[1] == kind]

    def net(self, name):
        found = [a for a in self.of("NET") if decode(a.key[2]) == ["NET", name]]
        if len(found) != 1:
            raise ValueError(f"Unknown or ambiguous net {name}")
        return found[0]

    def connections(self, name):
        refs = {
            a.body["parentId"]: a.body["value"]
            for a in self.of("ATTR")
            if a.body["key"] == "Designator"
        }
        pins = []
        for a in self.of("PAD_NET"):
            if a.body["padNet"] == name:
                _, owner, pin, local = decode(a.key[2])
                pins.append(
                    {
                        "ref": refs[owner],
                        "pin": pin,
                        "pad": local,
                        "source": a.location(),
                    }
                )
        net = self.net(name)
        return {
            "name": name,
            "settings": net.body,
            "source": net.location(),
            "pins": pins,
            "copper": [
                a.location() for a in self.atoms if a.body.get("netName") == name
            ],
        }


@dataclass
class Board:
    uuid: str
    title: str
    pcbs: list[Document]
    sheets: list[Document]

    @property
    def pcb(self):
        if len(self.pcbs) != 1:
            raise ValueError("Expected exactly one PCB")
        return self.pcbs[0]


_SAVED_CLIENT = object()


def _valid_client(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{16}", value) is not None


def definition(rows):
    result = []
    for atom in rows:
        header, body = atom.header, atom.body
        if atom.key[1] == "DOCHEAD":
            header, body = header.copy(), body.copy()
            body.pop("user", None)
            if (
                body.get("docType") in ("SYMBOL", "DEVICE", "FOOTPRINT", "BLOB")
                and isinstance(body.get("version"), str)
                and body["version"]
            ):
                # TDocHead.client identifies the saving client, not the library revision.
                client = body.get("client")
                if _valid_client(client):
                    body["client"] = _SAVED_CLIENT
                # Embedding the same revision in another page gives it a new save stamp.
                for record, field in ((header, "ticket"), (body, "updateTime")):
                    if type(record.get(field)) is int and record[field] >= 0:
                        record[field] = 0
        result.append((header, body))
    return result


def _same_value(left, right):
    # Python equates JSON true and 1, including in nested unknown fields.
    if left is right:
        return True
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _same_value(value, right[key]) for key, value in left.items()
        )
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(
            _same_value(a, b) for a, b in zip(left, right)
        )
    return left == right


def _same_definition(original, replica, streams):
    if len(original) != len(replica):
        return False
    head = definition(original[:1])[0]
    if not _same_value(head, definition(replica[:1])[0]):
        return False

    # At load time these atoms refer to the exact input lines. Compare the
    # active rows in order, even if deleted records shifted their line numbers.
    a = streams[original[0].path].lines
    b = streams[replica[0].path].lines
    left, right = original[1:], replica[1:]
    if all(a[x.line - 1] == b[y.line - 1] for x, y in zip(left, right)):
        return True
    # Whitespace and object key ordering may differ without changing a value.
    if all(
        _same_value(x.header, y.header) and _same_value(x.body, y.body)
        for x, y in zip(left, right)
    ):
        return True
    # Only versioned library documents with valid saving clients have this marker.
    if head[1].get("client") is not _SAVED_CLIENT:
        return False

    # The editor can renumber an entire run when embedding it in another file.
    # A per-record firstTicket must identify the peer's original ticket.
    offset = None
    for first_row, second_row in zip(left, right):
        a, b = first_row.header.copy(), second_row.header.copy()
        body, value = first_row.body, second_row.body
        for record in (a, b):
            if type(record.get("ticket")) is not int or record["ticket"] < 0:
                return False
            if "client" in record:
                if not _valid_client(record.pop("client")):
                    return False
            elif "firstTicket" in record:
                return False
        x, y = a.pop("ticket"), b.pop("ticket")
        if "firstTicket" in a or "firstTicket" in b:
            first, peer = (a, y) if "firstTicket" in a else (b, x)
            ticket = first.pop("firstTicket")
            if type(ticket) is not int or ticket != peer:
                return False
        elif offset is None:
            offset = y - x
        elif offset != y - x:
            return False
        if not _same_value(a, b) or not _same_value(body, value):
            return False
    return True


# Private, in-process cache only. Never load marshal data from files or a
# bridge. _snapshot encodes plain values freshly validated by Stream.parse.
def _unpack_records(data):
    return marshal.loads(zlib.decompress(data))


class _CandidateDocument(Document):
    """One candidate owns its decoded atoms, including source/deletion aliases."""

    def __init__(self, path, uid, kind, data):
        self.path = path
        self._uid = uid
        self._data = data
        self._kind = kind

    @property
    def kind(self):
        return super().kind if "atoms" in vars(self) else self._kind

    @cached_property
    def _history(self):
        return [
            (Atom(self.path, self._uid, n, h, b), active)
            for n, h, b, active in _unpack_records(self._data)
        ]

    @cached_property
    def atoms(self):
        return [a for a, active in self._history if active]


class _CandidateStream(Stream):
    """Defer unrelated pages and embedded libraries until a candidate reads them."""

    def __init__(self, path, lines, snapshot):
        self.lines = lines.copy()
        self._snapshot = snapshot
        self._docs = {
            uid: _CandidateDocument(path, uid, kind, data)
            for uid, kind, data in snapshot
        }

    @cached_property
    def active(self):
        return {uid: doc.atoms for uid, doc in self._docs.items()}

    @cached_property
    def atoms(self):
        return [a for doc in self._docs.values() for a, _ in doc._history]

    def _private_records(self):
        return {
            uid: [(h, b) for n, h, b, active in _unpack_records(data) if active]
            for uid, _, data in self._snapshot
        }


def _snapshot(stream):
    # Only share immutable representations of the already-validated source.
    # A deleted record and its deletion marker both remain in the history.
    if not hasattr(stream, "_snapshot"):
        saved = Stream.parse(stream.encode())
        active = {a.line for rows in saved.active.values() for a in rows}
        records = defaultdict(list)
        for a in saved.atoms:
            records[a.uuid].append((a.line, a.header, a.body, a.line in active))
        stream._snapshot = tuple(
            (
                uid,
                saved.active[uid][0].body.get("docType"),
                zlib.compress(marshal.dumps(rows), 1),
            )
            for uid, rows in records.items()
        )
    return stream._snapshot


class InvalidProfile(ValueError):
    """A saved manifest contains invalid project metadata."""


class Project:
    @classmethod
    def read(cls, manifest):
        path = Path(manifest)
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("Project manifest and root must not be links")
        return cls(path.resolve(strict=True))

    def __init__(self, path):
        self.manifest = path
        root = path.parent
        if path.suffix != ".eprj3" or len(list(root.glob("*.eprj3"))) != 1:
            raise ValueError("Expected one folder manifest")
        self.files, folders = tree_inventory(root)
        self.digest = digest(self.files)
        manifest = decode(path.read_text(encoding="utf-8-sig"))
        if not isinstance(manifest, dict) or "profile" not in manifest:
            raise InvalidProfile("Expected profile object")
        self.profile = manifest["profile"]
        self.config = manifest.get("config")
        if not isinstance(self.profile, dict):
            raise InvalidProfile("Expected profile object")
        self.streams = {}
        self.documents = defaultdict(list)
        self.users = defaultdict(list)
        self.boards = {}
        self.duplicates = []
        for name in self.files:
            if Path(name).suffix not in {".epcb2", ".ecfg", ".esch2", ".eins"}:
                continue
            stream = Stream.parse((root / name).read_bytes(), name)
            self.streams[name] = stream
            for uid, rows in stream.active.items():
                doc = Document(rows)
                copies = self.documents[uid]
                if copies and not _same_definition(copies[0].atoms, rows, self.streams):
                    raise ValueError(f"Conflicting definition {uid} in {name}")
                copies.append(doc)
                seen = set()
                for a in rows:
                    if a.key[2] is not None and a.key in seen:
                        self.duplicates.append(a.location())
                    seen.add(a.key)

        def entries(section):
            items = self.profile.get(section, {})
            if not isinstance(items, dict):
                raise InvalidProfile(f"Expected {section} object")
            for uid, entry in items.items():
                if not uid or not isinstance(entry, dict) or uid != entry.get("uuid"):
                    raise InvalidProfile(f"Profile ID mismatch {uid}")
                yield uid, entry

        for uid, b in entries("boards"):
            if not isinstance(b.get("title"), str):
                raise InvalidProfile(f"Invalid board title {uid}")
            self.boards[uid] = Board(uid, b["title"], [], [])
        for section, kind in [
            ("schematics", "SCH"),
            ("sheets", "SCH_PAGE"),
            ("pcbs", "PCB"),
        ]:
            for uid, info in entries(section):
                docs = self.documents.get(uid, [])
                if len(docs) != 1 or docs[0].kind != kind:
                    raise ValueError(f"Broken {section} reference {uid}")
                doc = docs[0]
                owner = info.get("board")
                field = "board"
                if kind == "SCH_PAGE":
                    owner = info["schematic_uuid"]
                    field = "schematic"
                for meta in doc.of("META"):
                    if meta.body.get(field, owner) != owner:
                        raise ValueError(f"Wrong {field} for {uid}")
                if kind == "SCH_PAGE":
                    owner = self.profile["schematics"][owner]["board"]
                if owner not in self.boards:
                    raise ValueError(f"Broken board reference {owner}")
                if kind == "PCB":
                    self.boards[owner].pcbs.append(doc)
                if kind == "SCH_PAGE":
                    self.boards[owner].sheets.append(doc)
                self._references(doc)
        for uid, docs in self.documents.items():
            section = {"SCH_PAGE": "sheets", "SCH": "schematics", "PCB": "pcbs"}.get(
                docs[0].kind
            )
            if section and uid not in self.profile.get(section, {}):
                raise ValueError(f"Unlinked {uid}")
        if (self.files, folders) != tree_inventory(root):
            raise ValueError("Project changed while reading")

    def _fork_saved(self):
        """Rebuild the reference graph with one lazy document per stream occurrence."""
        memo = {}
        for name, stream in self.streams.items():
            clone = _CandidateStream(name, stream.lines, _snapshot(stream))
            memo[id(stream)] = clone
            for uid, doc in clone._docs.items():
                for source in self.documents[uid]:
                    if (
                        source.path
                        if isinstance(source, _CandidateDocument)
                        else source.atoms[0].path
                    ) == name:
                        memo[id(source)] = doc
                        break
        return deepcopy(self, memo)

    def _references(self, doc):
        owners = {a.key[2] for a in doc.of("COMPONENT")}
        attrs = {}
        for a in doc.of("ATTR"):
            parent = a.body["parentId"]
            key = a.body["key"]
            if parent not in owners:
                continue
            if (parent, key) in attrs and key in {
                "Footprint",
                "Device",
                "Symbol",
                "Designator",
            }:
                raise ValueError(f"Duplicate attribute {a.location()}")
            attrs[parent, key] = a.body.get("value")
        for (parent, key), target in attrs.items():
            if key not in {"Footprint", "Device", "Symbol"} or not target:
                continue
            if (
                target not in self.documents
                or self.documents[target][0].kind != key.upper()
            ):
                raise ValueError(f"Broken {key} {target} at {doc.uuid}/{parent}")
            self.users[target].append(
                [doc.uuid, parent, attrs.get((parent, "Designator"))]
            )
        if doc.kind == "PCB":
            for a in doc.of("PAD_NET"):
                key = decode(a.key[2])
                if not isinstance(key, list) or len(key) != 4 or key[0] != "PAD_NET":
                    raise ValueError(f"Malformed pad reference {a.location()}")
                _, owner, pin, pad = key
                fp = attrs.get((owner, "Footprint"))
                if not fp or not any(
                    p.key[2] == pad and p.body["num"] == pin
                    for p in self.documents[fp][0].of("PAD")
                ):
                    raise ValueError(f"Broken pad reference {a.location()}")

    def board(self, uuid=None):
        if uuid is None:
            if len(self.boards) != 1:
                raise ValueError("Select board by UUID")
            return next(iter(self.boards.values()))
        return self.boards[uuid]

    def summary(self):
        return {
            "source": "saved files",
            "sha256": self.digest,
            "files": self.files,
            "duplicates": self.duplicates,
            "boards": [
                {
                    "uuid": b.uuid,
                    "title": b.title,
                    "pcbs": [d.uuid for d in b.pcbs],
                    "sheets": [d.uuid for d in b.sheets],
                }
                for b in self.boards.values()
            ],
            "documents": [
                {
                    "uuid": uid,
                    "kind": d.kind,
                    "path": d.atoms[0].path,
                    "version": d.atoms[0].body.get("editVersion"),
                    "records": Counter(a.key[1] for a in d.atoms),
                }
                for uid, docs in self.documents.items()
                for d in docs
            ],
            "users": self.users,
        }

    def edit(self, *, expected_digest):
        from .transaction import Edit

        return Edit(self, expected_digest)
