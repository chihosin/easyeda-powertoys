"""Versioned library documents from saved Pro projects."""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from .eprj3 import Document, Project, Stream, compact, decode, inventory
from .transaction import _publish, _replace_fields, publish_copy

KINDS = {"DEVICE", "SYMBOL", "FOOTPRINT", "BLOB"}
LINKS = {"Symbol": "SYMBOL", "Footprint": "FOOTPRINT", "Device": "DEVICE"}


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _metadata(doc):
    if doc.kind == "BLOB":
        return {}
    rows = doc.of("META")
    if len(rows) != 1:
        raise ValueError(f"Expected one META for {doc.uuid}")
    return rows[0].body


def _scope(doc):
    meta = _metadata(doc)
    return (
        doc.kind,
        meta.get("source") or doc.uuid,
        doc.atoms[0].body.get("version") or "",
    )


def _raw(project, doc):
    stream = project.streams[doc.atoms[0].path]
    return b"".join(
        stream.lines[a.line - 1] for a in stream.atoms if a.uuid == doc.uuid
    )


def _bindings(doc):
    return _metadata(doc).get("attributes", {}) if doc.kind == "DEVICE" else {}


_MODEL_SUFFIXES = {".step", ".stp", ".wrl", ".obj", ".stl", ".glb", ".gltf"}


def _external_path(key):
    return key.startswith("/") or ":" in key or "\\" in key or ".." in key.split("/")


def _model_status(key, files):
    """Classify saved strings against the inventory without probing the host."""
    # Keep the empty values accepted by schema-1 library archives.
    if not key:
        return "unspecified"
    if not isinstance(key, str):
        return "invalid"
    if re.fullmatch("[a-fA-F0-9]{16,64}(?:[|][a-fA-F0-9]{16,64})?", key):
        return "library_reference"
    if _external_path(key):
        return "external"

    # Pro may store a filename followed by an absolute library directory.
    # Windows drive and UNC paths are already external on every host.
    name, separator, directory = key.partition("|")
    path = PurePosixPath(name)
    if path.suffix.lower() not in _MODEL_SUFFIXES or "\0" in key:
        return "unverified"
    if separator:
        if path.name == name and directory.startswith("/") and "|" not in directory:
            return "external"
        return "unverified"
    if path.as_posix() != key:
        return "unverified"
    return "project_file" if key in files else "missing"


def _model(uid, props, files):
    key = props.get("3D Model")
    transform = props.get("3D Model Transform")
    row = {
        "device": uid,
        "model": key,
        "title": props.get("3D Model Title"),
        "transform": transform,
    }
    if transform:
        try:
            data = [float(x) for x in transform.split(",")]
            if len(data) != 9 or not all(map(math.isfinite, data)):
                raise ValueError("Invalid transform")
            row["values"] = data
        except (ValueError, AttributeError):
            row["invalid_transform"] = True
    row["status"] = _model_status(key, files)
    if row["status"] == "project_file":
        row["sha256"] = files[key]
    return row


class Library:
    def __init__(self, project: Project):
        self.project = project
        self.docs = {
            k: v[0] for k, v in project.documents.items() if v[0].kind in KINDS
        }

    def health(self, *, require_embedded=False, include_unused=True):
        project = self.project
        issues = []
        models = []
        assets = []
        names = defaultdict(list)

        def issue(code, uid, **details):
            issues.append({"code": code, "uuid": uid, **details})

        used = set(project.users)
        for uid in tuple(used):
            used.update(
                v for k, v in _bindings(self.docs[uid]).items() if k in LINKS and v
            )
        for uid, doc in sorted(self.docs.items()):
            kind, identity, revision = _scope(doc)
            meta = _metadata(doc)
            title = meta.get("title", "")
            if title:
                names[kind, title].append(uid)
            if include_unused or uid in used:
                assets.append(
                    {
                        "uuid": uid,
                        "kind": kind,
                        "revision": revision,
                        "identity": identity,
                        "title": title,
                        "users": project.users.get(uid, []),
                        "copies": [
                            d.atoms[0].location() for d in project.documents[uid]
                        ],
                    }
                )
            if kind != "DEVICE":
                continue
            props = _bindings(doc)
            for link, expected in LINKS.items():
                target = props.get(link)
                if target and (
                    target not in self.docs or self.docs[target].kind != expected
                ):
                    issue("WRONG_BINDING", uid, key=link, target=target)
            row = _model(uid, props, project.files)
            models.append(row)
            if row.get("invalid_transform"):
                issue("INVALID_TRANSFORM", uid)
            if row["status"] == "missing":
                issue("MISSING_MODEL", uid)
            elif row["status"] == "external":
                issue("EXTERNAL_MODEL", uid, availability="unverified")
            elif row["status"] in {"invalid", "unverified"}:
                issue("UNVERIFIED_MODEL", uid)
            elif require_embedded:
                issue("NOT_EMBEDDED", uid)
        for copies in project.documents.values():
            doc = copies[0]
            if doc.kind not in ("PCB", "SCH_PAGE"):
                continue
            fields = defaultdict(dict)
            for a in doc.of("ATTR"):
                fields[a.body["parentId"]][a.body["key"]] = a.body.get("value")
            for item in doc.of("COMPONENT"):
                props = fields[item.key[2]]
                device = props.get("Device")
                if not device:
                    continue
                base = _bindings(self.docs[device])
                for key in ("Symbol", "Footprint"):
                    if base.get(key) and props.get(key) and props[key] != base[key]:
                        issue(
                            "INSTANCE_OVERRIDE",
                            device,
                            key=key,
                            source=item.location(),
                            default=base[key],
                            actual=props[key],
                            ref=props.get("Designator"),
                        )
        for row in project.duplicates:
            issue("DUPLICATE_RECORD", row["document"], source=row)
        return {
            "schema": 1,
            "project_sha256": project.digest,
            "assets": assets,
            "models": models,
            "model_status": dict(Counter(r["status"] for r in models)),
            "native_embedding": False,
            "issues": issues,
            "same_name": [
                {"kind": kind, "title": name, "uuids": keys}
                for (kind, name), keys in sorted(names.items())
                if len(keys) > 1
            ],
        }

    def extract(self, destination, *, include_models=False):
        project = self.project
        dest = Path(destination)
        parent = dest.parent.resolve(strict=True)
        if dest.is_symlink() or dest.resolve().is_relative_to(project.manifest.parent):
            raise ValueError("Library must be outside the input")
        report = self.health()
        if any(
            x["code"] in ("WRONG_BINDING", "DUPLICATE_RECORD") for x in report["issues"]
        ):
            raise ValueError("Invalid library binding or duplicate source")
        objects = {}
        for asset in report["assets"]:
            data = _raw(project, self.docs[asset["uuid"]])
            asset["sha256"] = _sha(data)
            objects["objects/" + asset["sha256"]] = data
        if include_models:
            for model in report["models"]:
                if model["status"] == "project_file":
                    data = (project.manifest.parent / model["model"]).read_bytes()
                    if _sha(data) != model["sha256"]:
                        raise ValueError("Stale model")
                    objects["models/" + model["sha256"]] = data
        report["include_models"] = include_models
        raw = (compact(report) + "\n").encode()
        if inventory(project.manifest.parent) != project.files:
            raise ValueError("Stale library source")
        if dest.exists():
            if load_bundle(dest) != report:
                raise ValueError("Library destination contains another revision")
            created = 0
        else:
            with TemporaryDirectory(dir=parent) as tmp:
                stage = Path(tmp) / "new"
                stage.mkdir()
                (stage / "library.json").write_bytes(raw)
                for name, data in objects.items():
                    path = stage / name
                    path.parent.mkdir(exist_ok=True)
                    path.write_bytes(data)
                if load_bundle(stage) != report:
                    raise ValueError("Library re-read failed")
                _publish(stage, dest)
            created = len(objects)
        return {
            "manifest": str(dest / "library.json"),
            "created": created,
            "objects": len(objects),
            "sha256": _sha(raw),
            "issues": report["issues"],
            "native_embedding": False,
        }


def _read_bundle(directory):
    root = Path(directory)
    members = inventory(root)
    report = decode((root / "library.json").read_text(encoding="utf-8"))
    if type(report.get("schema")) is not int or report["schema"] != 1:
        raise ValueError("Unknown library schema")
    expected = {"library.json"}
    docs = {}
    for row in report["assets"]:
        digest = row["sha256"]
        name = "objects/" + digest
        if members.get(name) != digest:
            raise ValueError("Object integrity failure")
        expected.add(name)
        data = (root / name).read_bytes()
        if _sha(data) != digest:
            raise ValueError("Object integrity failure")
        stream = Stream.parse(data)
        if len(stream.active) != 1:
            raise ValueError("Expected one library document")
        doc = Document(next(iter(stream.active.values())))
        if (
            doc.uuid in docs
            or doc.uuid != row["uuid"]
            or doc.kind not in KINDS
            or _metadata(doc).get("title", "") != row["title"]
            or _scope(doc) != (row["kind"], row["identity"], row["revision"])
        ):
            raise ValueError("Invalid object identity")
        docs[doc.uuid] = doc
    devices = {uid for uid, doc in docs.items() if doc.kind == "DEVICE"}
    missing = {i["uuid"] for i in report["issues"] if i["code"] == "MISSING_MODEL"}
    for row in report["models"]:
        uid = row["device"]
        if uid not in devices:
            raise ValueError("Model identity mismatch")
        devices.remove(uid)
        files = {}
        if row["status"] == "project_file":
            digest = row.get("sha256")
            if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
                raise ValueError("Model integrity failure")
            files[row["model"]] = digest
            if report["include_models"]:
                name = "models/" + digest
                if members.get(name) != digest:
                    raise ValueError("Model integrity failure")
                expected.add(name)
        expected_model = _model(uid, _bindings(docs[uid]), files)
        # Older schema-1 archives recorded unknown keys as missing. Preserve
        # that historical diagnosis only for an otherwise identical binding.
        if (
            uid in missing
            and row["status"] == "missing"
            and expected_model["status"] in {"external", "unverified"}
            and not _external_path(expected_model["model"])
        ):
            expected_model["status"] = "missing"
        if row != expected_model:
            raise ValueError(f"Model binding mismatch for {uid}")
    if devices:
        raise ValueError("Model metadata missing")
    if set(members) != expected:
        raise ValueError("Unexpected files in bundle")
    return report, docs


def load_bundle(directory):
    return _read_bundle(directory)[0]


def _mapped_fields(fields, mapping):
    result = fields.copy()
    for key in LINKS:
        if fields.get(key) in mapping:
            result[key] = mapping[fields[key]]
        tag = key + "Name"
        if isinstance(fields.get(tag), str) and fields[tag].lstrip().startswith("{"):
            meta = decode(fields[tag])
            if meta.get("uuid") in mapping:
                result[tag] = _replace_fields(
                    fields[tag],
                    len(fields[tag]) - len(fields[tag].lstrip()),
                    meta,
                    dict(meta, uuid=mapping[meta["uuid"]]),
                )
    return result


def _record(atom, mapping):
    body = atom.body
    if atom.key[1] == "DOCHEAD" and atom.uuid in mapping:
        return dict(body, uuid=mapping[atom.uuid])
    if (
        atom.key[1] == "ATTR"
        and body.get("key") in LINKS
        and body.get("value") in mapping
    ):
        return dict(body, value=mapping[body["value"]])
    if atom.key[1] == "META" and "attributes" in body:
        return dict(body, attributes=_mapped_fields(body["attributes"], mapping))
    if atom.key[1] == "COMPONENT" and "attrs" in body:
        return dict(body, attrs=_mapped_fields(body["attrs"], mapping))
    return body


def _signature(doc, mapping):
    return [(a.key[1:], _record(a, mapping)) for a in doc.atoms[1:]]


@dataclass(frozen=True)
class Relink:
    project: Project
    _mapping: tuple
    _bundle_digest: str

    def preview(self):
        return {
            "baseline": self.project.digest,
            "library": self._bundle_digest,
            "actions": [
                {
                    "uuid": old,
                    "target": new,
                    "kind": self.project.documents[old][0].kind,
                    "copies": [
                        d.atoms[0].location() for d in self.project.documents[old]
                    ],
                }
                for old, new in self._mapping
            ],
        }

    def updates(self):
        from .transaction import _replace_body

        source = Project.read(self.project.manifest)
        if source.digest != self.project.digest:
            raise ValueError("Stale project")
        mapping = dict(self._mapping)
        result = {}
        for name, stream in source.streams.items():
            lines = stream.lines.copy()
            for rows in stream.active.values():
                for a in rows:
                    value = _record(a, mapping)
                    if value != a.body:
                        lines[a.line - 1] = _replace_body(
                            lines[a.line - 1], a.body, value
                        )
            if lines != stream.lines:
                data = b"".join(lines)
                Stream.parse(data, name)
                result[name] = data
        return result

    def verify(self, candidate, report):
        from .schematic import Schematic
        from .schematic_graph import compare_netlist

        comparison = compare_netlist(Schematic(candidate).graph(), report)
        if comparison["differences"]:
            raise ValueError("Library change disconnected a terminal")
        mapping = dict(self._mapping)
        for old, new in mapping.items():
            if old in candidate.documents or new not in candidate.documents:
                raise ValueError("Library reference was not replaced")
            prior = self.project.documents[old][0]
            current = candidate.documents[new][0]
            if _scope(prior) != _scope(current) or _signature(
                prior, mapping
            ) != _signature(current, {}):
                raise ValueError("A library definition changed on replay")
        attrs = defaultdict(dict)
        for row in candidate.board().pcb.of("ATTR"):
            attrs[row.body["parentId"]][row.body["key"]] = row.body.get("value")
        count = 0
        for part in report["components"]:
            props = attrs[part["PrimitiveId"]]
            if (
                props.get("Footprint") != part["Footprint"]["uuid"]
                or props.get("Designator") != part["Designator"]
            ):
                raise ValueError("Native footprint or designator differs")
            device = props.get("Device")
            if not device:
                continue
            expected = _bindings(candidate.documents[device][0])
            live = report["pcbNetlist"]["components"][part["UniqueId"]]["props"]
            if live.get("Device") != device:
                raise ValueError("Native device differs")
            for field in ("3D Model", "3D Model Transform"):
                if expected.get(field) and expected[field] != live.get(field):
                    raise ValueError(f"Native {field} differs")
            for page in report["sheets"].values():
                linked = page["netlist"]["components"][part["UniqueId"]]["props"]
                if linked.get("Device") != device or linked.get(
                    "Symbol"
                ) != expected.get("Symbol"):
                    raise ValueError("Native symbol differs")
            count += 1
        return {**comparison, "devices": count}

    def write_copy(self, destination, *, client):
        from .native import _require_edit_client, validate_sources
        from .schematic import Schematic
        from .schematic_graph import connection_key

        _require_edit_client(client)
        before = self.project
        old = connection_key(Schematic(before).graph())

        def validate(path):
            saved = Project.read(path)
            if old != connection_key(Schematic(saved).graph()):
                raise ValueError("Relinking changed pad identities or connections")
            validate_sources(client, saved)

        return publish_copy(
            before.manifest, destination, before.digest, self.updates(), validate
        )


def relink(project, directory, *, expected_digest):
    if project.digest != expected_digest:
        raise ValueError("Stale project")
    report, docs = _read_bundle(directory)
    library = Library(project)
    if project.duplicates or any(
        r["code"] == "WRONG_BINDING" for r in library.health()["issues"]
    ):
        raise ValueError("Broken library binding")
    lookup = defaultdict(list)
    for doc in docs.values():
        lookup[_scope(doc)].append(doc)
    mapping = {}
    for uid, doc in library.docs.items():
        if doc.kind == "BLOB":
            continue
        matches = lookup[_scope(doc)]
        if len(matches) != 1 or not _scope(doc)[2]:
            raise ValueError(f"Missing or ambiguous revision for {uid}")
        target = matches[0]
        if target.uuid != uid:
            if (
                target.uuid in project.documents
                or target.uuid in mapping.values()
                or uid in project.profile.get("blockSymbols", {})
            ):
                raise ValueError("Library UUID collision or unsupported block symbol")
            mapping[uid] = target.uuid
    for uid, doc in library.docs.items():
        if doc.kind != "BLOB" and _signature(doc, mapping) != _signature(
            docs[mapping.get(uid, uid)], {}
        ):
            raise ValueError(f"Conflicting revision content for {uid}")
    return Relink(
        project, tuple(sorted(mapping.items())), _sha((compact(report) + "\n").encode())
    )
