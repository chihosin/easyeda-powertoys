"""Scoped META edits and board-specific SDK data in the folder manifest."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, replace
from functools import cached_property
from pathlib import Path

from .board_artwork import ARTWORK, DrillSymbolProfile, encode, restore
from .eprj3 import decode
from .pcb_metadata import BoardProperty
from .transaction import _replace_fields, patch

_NATIVE = ("title", "description")


def section(data, uid, create=False):
    for key in ("easyeda_monkey", "boards", uid):
        data = data.setdefault(key, {}) if create else data.get(key, {})
        if not isinstance(data, dict):
            raise TypeError(f"Invalid SDK board metadata at {key!r}")
    return data


def custom_properties(pcb):
    entries = pcb._settings.get("properties", {})
    if not isinstance(entries, dict) or any(
        key in _NATIVE or not isinstance(value, str) for key, value in entries.items()
    ):
        raise ValueError("Invalid or ambiguous board properties")
    for key, value in entries.items():
        yield BoardProperty(key, value, location(pcb, key))
    if pcb.design._pcb_property_scope == "custom":
        aliases = pcb._settings.get("custom_meta", {})
        if not isinstance(aliases, dict) or any(
            key not in _NATIVE or not isinstance(value, str)
            for key, value in aliases.items()
        ):
            raise ValueError("Invalid custom title or description")
        for key, value in aliases.items():
            yield BoardProperty(key, value, location(pcb, key))


def location(pcb, key):
    return replace(
        pcb.source, path=pcb.design.project_path, line=1, record_id="property:" + key
    )


class BoardPatch:
    """One board, two namespaces. Never treat a custom string as an ATTR."""

    def __init__(self, pcb):
        self.pcb = pcb
        self.changes = {}

    def change(self, kind, key, original, new):
        board = self.pcb
        owner = board.design
        owner.assert_current()
        if (
            owner._edits
            or board._geometry is not None
            or owner._schematic_edit is not None
            or board.project._manifest_updates()
        ):
            raise ValueError("Use a separate candidate for board metadata")
        address = (kind, key)
        if address in self.changes:
            original = self.changes[address][0]
        if original == new:
            self.changes.pop(address, None)
        else:
            self.changes[address] = (original, deepcopy(new))
        owner._board_patch = self if self.changes else None

    def preview(self):
        pcb = self.pcb
        return {
            "baseline": pcb.design.version,
            "status": "planned",
            "actions": [
                {
                    "path": pcb._index["META"][0].path
                    if kind == "META"
                    else pcb.design.project_path.name,
                    "document": pcb.uuid,
                    "type": kind,
                    "id": key,
                    "expected": deepcopy(old),
                    "value": deepcopy(new),
                }
                for (kind, key), (old, new) in self.changes.items()
            ],
        }

    @property
    def rename_member(self):
        if ("META", "title") not in self.changes:
            return None
        name = self.changes["META", "title"][1]
        (row,) = self.pcb._index["META"]
        src = Path(row.path)
        dest = src.with_name(name + ".epcb2")
        if src == dest:
            return None
        if (
            sum(
                records[0].body.get("docType") == "PCB"
                for records in self.pcb.project.source.streams[row.path].active.values()
            )
            != 1
        ):
            raise ValueError("Cannot rename a shared PCB member")
        return row.path, dest.as_posix()

    def updates(self):
        result = {}
        board = self.pcb
        project = board.project
        data = decode(project._manifest)
        native = {}
        for (kind, key), (_, new) in self.changes.items():
            if kind == "META":
                native[key] = new
                if key == "title":
                    data["profile"]["pcbs"][board.uuid]["title"] = new
            else:
                target = section(data, board.uuid, True)
                if kind == "BOARD_PROPERTY":
                    target = target.setdefault("properties", {})
                if new is None:
                    target.pop(key, None)
                else:
                    target[key] = new
        if native:
            (row,) = board._index["META"]
            stream = project.source.streams[row.path]
            docs = stream.documents()
            (body,) = (b for h, b in docs[board.uuid] if h["type"] == "META")
            body.update(native)
            result[row.path] = patch(stream, docs)
        before = decode(project._manifest)
        if data != before:
            text = project._manifest.decode()
            start = len(text) - len(text.lstrip("\ufeff \t\r\n"))
            from .project_builder import manifest_bytes

            if project._manifest == manifest_bytes(before):
                raw = manifest_bytes(data)
            else:
                raw = _replace_fields(text, start, before, data).encode()
            if decode(raw) != data:
                raise ValueError("Board manifest patch failed round trip")
            result[project.project_path.name] = raw
        return result


class BoardMetadata:
    @cached_property
    def _settings(self):
        return section(self.project.to_json(), self.uuid)

    def _set_setting(self, key, value):
        patch = self.design._board_patch or BoardPatch(self)
        patch.change("BOARD_SETTING", key, self._settings.get(key), value)
        if value is None:
            self._settings.pop(key, None)
        else:
            self._settings[key] = deepcopy(value)

    def _artwork(self, name):
        cache = self.__dict__.setdefault("_drawings", {})
        if name not in cache:
            kind = next(cls for cls, group in ARTWORK.items() if group == name)
            cache[name] = restore(self._settings.get(name, []), list[kind])
        return cache[name]

    def _check_drawings(self):
        for group, entries in self.__dict__.get("_drawings", {}).items():
            if encode(entries) != self._settings.get(group, []):
                raise ValueError("A bound drawing was modified outside its transaction")

    def _edit_artwork(self, obj, *, remove):
        name = ARTWORK[type(obj)]
        entries = list(self._artwork(name))
        if remove:
            index = next((i for i, item in enumerate(entries) if item is obj), None)
            if index is None:
                return False
            if getattr(obj, "locked", False):
                raise PermissionError("Locked drawing")
            del entries[index]
        else:
            if obj.uuid and any(
                getattr(item, "uuid", None) == obj.uuid for item in self.objects
            ):
                raise ValueError("Duplicate drawing UUID")
            entries.append(obj)
        data = encode(entries)
        restore(data, list[type(obj)])
        self._set_setting(name, data or None)
        self._drawings[name] = entries
        return True if remove else obj

    @property
    def paper(self) -> str:
        value = self._settings.get("paper", "A4")
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Invalid board paper")
        return value

    @paper.setter
    def paper(self, value: str):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Invalid board paper")
        self._set_setting("paper", value)

    @property
    def title_block(self):
        from .schematic_types import TitleBlock

        data = self._settings.get("title_block")
        if data is not None:
            fields = deepcopy(data)
            fields["comments"] = {
                int(k): v for k, v in fields.get("comments", {}).items()
            }
            return TitleBlock(**fields)
        return None

    @title_block.setter
    def title_block(self, value):
        from .schematic_types import TitleBlock

        if value is not None and not isinstance(value, TitleBlock):
            raise TypeError("Expected a TitleBlock")
        data = asdict(value) if value is not None else None
        if data is not None:
            data["comments"] = {str(k): v for k, v in value.comments.items()}
        self._set_setting("title_block", data)

    @property
    def drill_symbol_profile(self):
        data = self._settings.get("drill_symbol_profile")
        return restore(data, DrillSymbolProfile) if data is not None else None

    @drill_symbol_profile.setter
    def drill_symbol_profile(self, value):
        if value is not None and not isinstance(value, DrillSymbolProfile):
            raise TypeError("Expected a DrillSymbolProfile")
        self._set_setting(
            "drill_symbol_profile", encode(value) if value is not None else None
        )

    @property
    def variants(self):
        """The project registry is shared by its board and assembly documents."""
        return self.project.variants

    @property
    def legacy_teardrops(self) -> bool:
        """KiCad's legacy teardrop mode is distinct from Pro TEARDROP objects."""
        if self._index["TEARDROP"]:
            raise ValueError("Pro TEARDROP records do not specify a KiCad legacy mode")
        return False

    def teardrops(self) -> tuple[dict, ...]:
        """Read the saved Pro records without guessing a generation algorithm."""
        return tuple(deepcopy(a.body) for a in self._index["TEARDROP"])

    def _validate_plan(self, plan):
        from .assembly import apply_variant, read_assembly

        self.design.assert_current()
        apply_variant(read_assembly(self.project.source, self.design.board_uuid), plan)

    def _plans(self):
        plans = self._settings.get("assembly_plans", {})
        if not isinstance(plans, dict) or any(
            not isinstance(v, dict) or v.get("name") != k for k, v in plans.items()
        ):
            raise ValueError("Invalid assembly plan registry")
        return plans

    def set_assembly_plan(self, plan: dict) -> None:
        """Register an explicit, board-specific fit plan in SDK metadata."""
        self._validate_plan(plan)
        self._set_setting("assembly_plans", {**self._plans(), plan["name"]: plan})

    def assembly_plan(self, name: str) -> dict:
        """Check the plan against the current saved designators and part numbers."""
        plan = self._plans().get(name)
        if plan is None:
            raise ValueError(f"Unknown assembly plan: {name!r}")
        self._validate_plan(plan)
        return deepcopy(plan)

    @property
    def pad_to_paste_clearance_ratio(self) -> float:
        """Native PASTE expansions are absolute lengths, with no scale term."""
        rule = self._film_defaults("PASTE").get("PASTE")
        if rule is None or any("ratio" in k.lower() for k in rule):
            raise ValueError("Missing or unknown PASTE scale rule")
        _ = self.pad_to_paste_clearance
        return 0.0

    def set_property_value(self, key: str, value: str, *, create: bool = False) -> bool:
        if not create and self.get_property_object(key) is None:
            return False
        self.upsert_property(key, value)
        return True

    def upsert_property(self, key: str, value: str) -> BoardProperty:
        if not isinstance(value, str):
            raise TypeError("Expected a board property string")
        key = str(key)
        obj = self.get_property_object(key)
        native = key in _NATIVE and self.design._pcb_property_scope == "native"
        if native:
            if len(self._index["META"]) != 1:
                raise ValueError("A unique META record is required")
            if key == "title" and (
                not value.strip()
                or value in (".", "..")
                or any(c in "/\\:" or ord(c) < 32 for c in value)
            ):
                raise ValueError("Unsafe PCB title")
            source = replace(
                self._source(self._index["META"][0]), part_index=_NATIVE.index(key)
            )
        else:
            source = location(self, key)
        self._change_property(key, obj.value if obj else None, value)
        if obj is None:
            obj = BoardProperty(key, value, source)
            self._metadata["properties"] += (obj,)
            self.__dict__.pop("_by_source", None)
        else:
            object.__setattr__(obj, "value", value)
        return obj

    def _change_property(self, key, old, value):
        if key in _NATIVE and self.design._pcb_property_scope == "custom":
            # These two names cannot share the manifest namespace of native META.
            aliases = dict(self._settings.get("custom_meta", {}))
            if value is None:
                del aliases[key]
            else:
                aliases[key] = value
            self._set_setting("custom_meta", aliases or None)
            return
        patch = self.design._board_patch or BoardPatch(self)
        patch.change("META" if key in _NATIVE else "BOARD_PROPERTY", key, old, value)

    def remove_property(self, key: str) -> bool:
        obj = self.get_property_object(key)
        if obj is None:
            return False
        if obj.key in _NATIVE and self.design._pcb_property_scope == "native":
            raise ValueError("Native META fields cannot be removed")
        self._change_property(obj.key, obj.value, None)
        self._metadata["properties"] = tuple(p for p in self.properties if p is not obj)
        self.__dict__.pop("_by_source", None)
        return True
