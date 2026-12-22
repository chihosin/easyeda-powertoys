"""Prepare, validate, re-read and publish a closed project copy without replacement."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from .eprj3 import Project, Stream, compact, decode, digest, tree_inventory


def _publish(src, dest):
    if sys.platform == "win32":
        return os.rename(src, dest)
    libc = ctypes.CDLL(None, use_errno=True)
    a, b = os.fsencode(src), os.fsencode(dest)
    if sys.platform == "darwin":
        result = libc.renamex_np(a, b, 4)  # RENAME_EXCL
    else:
        result = libc.renameat2(-100, a, -100, b, 1)  # AT_FDCWD, RENAME_NOREPLACE
    if result:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), dest)


def publish_directory(stage, destination):
    """Atomically rename a staged directory without replacing an existing output."""
    if not Path(stage).is_dir() or Path(stage).is_symlink():
        raise ValueError("Expected a staged directory")
    _publish(stage, destination)


def publish_copy(
    source, destination, baseline, updates, validate, *, rename=None, rename_member=None
):
    """Validate exactly the requested files and atomically publish without replacement."""
    source, destination = Path(source), Path(destination)
    if source.is_symlink() or source.parent.is_symlink():
        raise ValueError("Unsafe project path")
    root = source.parent.resolve(strict=True)
    dest = destination.resolve()
    if (
        ".." in destination.parts
        or destination.is_symlink()
        or destination.parent.is_symlink()
        or dest.is_relative_to(root)
        or dest.exists()
    ):
        raise ValueError("Choose a new sibling directory")
    original, folders = tree_inventory(root)
    if digest(original) != baseline:
        raise ValueError("Stale project")
    name = source.name if rename is None else rename
    if (
        source.name not in original
        or source.suffix != ".eprj3"
        or not isinstance(name, str)
        or PureWindowsPath(name).name != name
        or Path(name).suffix != ".eprj3"
        or ":" in name
        or "\x00" in name
    ):
        raise ValueError("Invalid project manifest")
    expected = original.copy()
    updates = dict(updates)
    for member, data in updates.items():
        if member not in expected or "\\" in member or ":" in member:
            raise ValueError("Invalid project member")
        expected[member] = hashlib.sha256(data).hexdigest()

    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "candidate"
        shutil.copytree(root, stage, symlinks=True)
        if tree_inventory(stage) != (original, folders):
            raise ValueError("Changed input")
        for member, data in updates.items():
            (stage / member).write_bytes(data)
        if rename_member:
            old, new = rename_member
            src, dst = Path(old), Path(new)
            if (
                old not in updates
                or new in expected
                or dst.as_posix() != new
                or src.parent != dst.parent
                or src.suffix != ".epcb2"
                or dst.suffix != ".epcb2"
                or any(ch in new for ch in ("\\", ":", "\x00"))
                or (stage / dst).exists()
            ):
                raise ValueError("Invalid PCB member rename or name collision")
            _publish(stage / src, stage / dst)
            expected[new] = expected.pop(old)
        if name != source.name:
            if (stage / name).exists():
                raise ValueError("Manifest name collision")
            (stage / source.name).rename(stage / name)
            expected[name] = expected.pop(source.name)
        if tree_inventory(stage) != (expected, folders):
            raise ValueError("Unexpected staged files")
        validate(stage / name)
        if (
            destination.parent.resolve(strict=True) != dest.parent
            or tree_inventory(stage) != (expected, folders)
            or tree_inventory(root) != (original, folders)
        ):
            raise ValueError("Project changed during validation")
        _publish(stage, dest)
    return dest / name


def _replace_fields(text, start, old, new):
    decoder = json.JSONDecoder()

    def rewrite(pos, before, after):
        if compact(before) == compact(after):
            end = decoder.raw_decode(text, pos)[1]
            return text[pos:end], end
        mapping = isinstance(before, dict) and isinstance(after, dict)
        if not mapping and not (isinstance(before, list) and isinstance(after, list)):
            return compact(after), decoder.raw_decode(text, pos)[1]

        pieces = {}
        pos += 1
        leading = ""
        for i, key in enumerate(before if mapping else range(len(before))):
            separator = pos
            while text[pos] in " \t\r\n,":
                pos += 1
            if i == 0:
                leading = text[separator:pos]
            name = pos
            if mapping:
                field, pos = decoder.raw_decode(text, pos)
                if field != key:
                    raise ValueError("Incorrect source field")
                while text[pos] in " \t\r\n:":
                    pos += 1
            prefix = text[name:pos]
            retained = key in after if mapping else key < len(after)
            if retained:
                value, pos = rewrite(pos, before[key], after[key])
                if i + 1 < len(before):
                    stop = text.index(",", pos)
                    value += text[pos:stop]
                    pos = stop
                pieces[key] = (text[separator:name] if i else ",", prefix + value)
            else:
                pos = decoder.raw_decode(text, pos)[1]

        tail = pos
        while text[pos] in " \t\r\n":
            pos += 1
        result = ["{" if mapping else "[", leading]
        for i, key in enumerate(after if mapping else range(len(after))):
            if key in pieces:
                sep, value = pieces[key]
            else:
                sep = ","
                value = (compact(key) + ":" if mapping else "") + compact(after[key])
            if i:
                result.append(sep)
            result.append(value)
        result.append(text[tail : pos + 1])
        return "".join(result), pos + 1

    replacement, end = rewrite(start, old, new)
    return text[:start] + replacement + text[end:]


def _replace_body(line, old, new):
    text = line.decode()
    start = len(text) - len(text.lstrip("\ufeff \t"))
    _, pos = json.JSONDecoder().raw_decode(text, start)
    pos += 2  # The delimiter follows the complete header, including any quoted pipes.
    while text[pos] in " \t":
        pos += 1
    return _replace_fields(text, pos, old, new).encode()


def patch(stream, docs):
    """Retain all unaffected lines, including historical deletes and unknown fields."""
    stream = Stream.parse(stream.encode())
    if list(stream.active) != list(docs):
        raise ValueError("Document order changed")
    patches = {}
    for uid, atoms in stream.active.items():
        old = {(a.key[1], a.key[2]): a for a in atoms}
        new = {(h["type"], h.get("id")): (h, r) for h, r in docs[uid]}
        if len(old) != len(atoms) or len(new) != len(docs[uid]):
            raise ValueError("Duplicate source record")
        if [k for k in old if k in new] != [k for k in new if k in old]:
            raise ValueError("Reordered records")
        for key, a in old.items():
            if key not in new:
                patches[a.line] = b""
            elif compact(new[key]) != compact([a.header, a.body]):
                h, r = new[key]
                line = stream.lines[a.line - 1]
                if compact(h) != compact(a.header):
                    raise ValueError("Record header changed")
                patches[a.line] = _replace_body(line, a.body, r)
        added = []
        for key, (h, r) in new.items():
            if key not in old:
                added.append(compact(h) + "||" + compact(r) + "|\n")
            elif added:
                pos = old[key].line
                patches[pos] = "".join(added).encode() + patches.get(
                    pos, stream.lines[pos - 1]
                )
                added = []
        if added:
            pos = max(a.line for a in stream.atoms if a.uuid == uid)
            last = patches.get(pos, stream.lines[pos - 1])
            patches[pos] = (
                last
                + (b"\n" if last and not last.endswith(b"\n") else b"")
                + "".join(added).encode()
            )
    raw = b"".join(patches.get(i, line) for i, line in enumerate(stream.lines, 1))
    if compact(Stream.parse(raw).documents()) != compact(docs):
        raise ValueError("Unexpected changes on re-read")
    return raw


class Edit:
    def __init__(self, project, expected_digest):
        if project.digest != expected_digest:
            raise ValueError("Stale project")
        if project.duplicates:
            raise ValueError("Duplicate source record")
        self.project = project
        self._manifest = project.manifest
        self._baseline = expected_digest
        self.pcb = project.board().pcb
        self._actions = {}

    def set(self, record, field, *, expected, value):
        if (
            field != "retLine"
            or not any(a is record for a in self.pcb.atoms)
            or record.key[1] != "NET"
            or not record.key[2]
        ):
            raise ValueError("Only PCB NET.retLine supported")
        key = decode(record.key[2])
        if (
            not isinstance(key, list)
            or len(key) != 2
            or not isinstance(key[1], str)
            or self.pcb.net(key[1]) is not record
        ):
            raise ValueError("Incorrect NET identity")
        if (
            type(value) is not bool
            or type(expected) is not bool
            or record.body.get(field) is not expected
        ):
            raise ValueError("Invalid or stale field")
        if record.line in self._actions:
            raise ValueError("Duplicate edit")
        if value != expected:
            self._actions[record.line] = dict(
                **record.location(), field=field, expected=expected, value=value
            )

    @property
    def actions(self):
        return [dict(a) for a in self._actions.values()]

    def preview(self):
        return {"baseline": self._baseline, "actions": self.actions}

    def updates(self) -> dict[str, bytes]:
        """Recheck the saved baseline and return changed members without writing."""
        project = Project.read(self._manifest)
        checked = Edit(project, self._baseline)
        if not self._actions:
            return {}
        pcb = checked.pcb
        name = pcb.atoms[0].path
        stream = project.streams[name]
        docs = stream.documents()
        for record, (_, body) in zip(pcb.atoms, docs[pcb.uuid], strict=True):
            action = self._actions.get(record.line)
            if action is None:
                continue
            checked.set(
                record,
                action["field"],
                expected=action["expected"],
                value=action["value"],
            )
            body[action["field"]] = action["value"]
        if checked._actions != self._actions:
            raise ValueError("Incorrect target")
        return {name: patch(stream, docs)}

    def write_copy(self, destination, *, client):
        from .native import validate_source

        def validate(path):
            result = Project.read(path)
            for file in result.streams:
                validate_source(client, path.parent / file)

        return publish_copy(
            self._manifest, destination, self._baseline, self.updates(), validate
        )


@dataclass(frozen=True)
class CopyReceipt:
    path: Path
    baseline: str
    digest: str
    board: str
    pcb: str | None
    verification: str
    sessions: tuple[str, ...]
    violations: tuple[dict, ...]


def _check_properties(report, pcb, actions):
    if report["pcb"] != pcb.uuid:
        raise ValueError("Unexpected reopened PCB")
    atoms = Stream.parse(report["source"].encode()).active[pcb.uuid]
    for a in actions:
        if a["type"] == "META":
            # Pro 3 omits META from getDocumentSource(). The document tree
            # supplies the live name. The persisted META is checked in both cases.
            (saved,) = pcb.of("META")
            key = a["id"]
            values = [saved.body.get(key)]
            values.extend(row.body.get(key) for row in atoms if row.key[1] == "META")
            if key == "title":
                values.append(report.get("pcbTitle"))
            elif "pcbDescription" in report:
                values.append(report["pcbDescription"])
            if any(value != a["value"] for value in values):
                raise ValueError(f"Board metadata mismatch at {key}")
            continue
        if a["type"] in {"BOARD_SETTING", "BOARD_PROPERTY"}:
            # Only the staged manifest carries SDK-specific metadata.
            continue
        owners = [
            x.body["parentId"]
            for x in atoms
            if x.key[1] == "ATTR"
            and x.body.get("key") == "Designator"
            and x.body.get("value") == a["ref"]
        ]
        if len(owners) != 1:
            raise ValueError(f"Ambiguous owner {a['ref']}")
        matching = [
            x
            for x in atoms
            if x.key[1] == "ATTR"
            and x.body.get("parentId") == owners[0]
            and x.body.get("key") == a["property"]
        ]
        if a["value"] is None:
            if matching:
                raise ValueError(f"Deleted property survived reopen {a['id']}")
        elif (
            len(matching) != 1
            or matching[0].key[2] != a["id"]
            or matching[0].body.get("value") != a["value"]["value"]
        ):
            raise ValueError(f"Property mismatch at {a['id']}")


def save_properties(design, destination, client) -> CopyReceipt:
    """Validate a staged closed folder and retain diagnostics even for PCB-only edits."""
    from .native import examine, validate_source

    if client is None:
        raise ValueError("A local client is required")
    health = client.doctor(native_only=True)
    if (
        health["mode"] != "HALF_OFFLINE"
        or not health["bridge"]["connected"]
        or health["bridge"].get("versionMatch") is not True
    ):
        raise ValueError("A matching HALF_OFFLINE client is required")
    actions = design.preview()["actions"]
    sessions = []
    violations = []
    digests = []

    def validate(path):
        saved = Project.read(path)
        pcb = saved.board(design.board_uuid).pcb
        if pcb.uuid != design.pcb.uuid:
            raise ValueError("PCB changed during staging")
        if design._board_patch is not None:
            from .board_edit import section
            from .eprj3 import decode

            fields = section(decode(path.read_bytes()), pcb.uuid)
            for a in actions:
                if a["type"] == "META":
                    if (
                        a["id"] == "title"
                        and saved.profile["pcbs"][pcb.uuid].get("title") != a["value"]
                    ):
                        raise ValueError("PCB title and manifest disagree")
                    continue
                data = (
                    fields.get("properties", {})
                    if a["type"] == "BOARD_PROPERTY"
                    else fields
                )
                if data.get(a["id"]) != a["value"] or (
                    a["value"] is None and a["id"] in data
                ):
                    raise ValueError("Staged board extension mismatch")
        digests.append(saved.digest)
        for member in saved.streams:
            validate_source(client, path.parent / member)
        for _ in range(2):
            if client._desktop.call("mode", "query")["mode"] != "HALF_OFFLINE":
                raise ValueError("HALF_OFFLINE required")
            report = examine(client, path, schematic=False)
            if report["session"] in sessions:
                raise ValueError("Expected an independent reopen")
            sessions.append(report["session"])
            _check_properties(report, pcb, actions)
            violations[:] = report["drc"]["violations"]
            if tree_inventory(path.parent)[0] != saved.files:
                raise ValueError("Changed files after reopen")

    result = publish_copy(
        design.project_path,
        destination,
        design.version,
        design.updates(),
        validate,
        rename_member=design._board_patch.rename_member
        if design._board_patch is not None
        else None,
    )
    return CopyReceipt(
        result,
        design.version,
        digests[0],
        design.board_uuid,
        design.pcb.uuid,
        "pcb-reopened-and-board-manifest-read"
        if design._board_patch is not None
        else "pcb-properties-reopened",
        tuple(sessions),
        tuple(violations),
    )
