"""A saved EasyEDA Pro project and the file used to open it.

Adapted from kicad_project.py at c85d679c8de4bbba2abe9d966185f7d45cc93556.
Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""

# Keep upstream public forward-reference spelling for introspection.
# ruff: noqa: UP037
from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .eprj3 import Project, decode, inventory

if TYPE_CHECKING:
    from .easyeda_design import EasyEDADesign
    from .easyeda_pcb import EasyEDAPcb
    from .easyeda_schematic import EasyEDASchematic
    from .project_builder import Draft

_MEMBER_KINDS = {
    ".epcb2": "PCB",
    ".ecfg": "SCH",
    ".esch2": "SCH_PAGE",
    ".eins": "INSTANCE",
}


_PROTECTED = {
    "easyeda_monkey",
    "profile",
    "name",
    "config",
    "format",
    "boards",
    "owner_uuid",
    "creator_uuid",
    "modifier_uuid",
    "branch_uuid",
    "ticket",
    "g_ticket",
    "default_sheet",
    "pcb_count",
}


@dataclass(frozen=True)
class ProjectVariant:
    """One explicit name in the project-side catalog."""

    name: str
    description: str | None = None

    @classmethod
    def from_json_dict(cls, data: dict[str, Any]) -> ProjectVariant:
        description = data.get("description")
        return cls(
            str(data.get("name") or ""),
            None if description is None else str(description),
        )


@dataclass(frozen=True)
class EasyEDAProjectFiles:
    project_dir: Path
    project_file: Path
    schematic_file: Path | None = None
    pcb_file: Path | None = None


@dataclass(frozen=True)
class EasyEDAProject:
    """One saved snapshot. Board selection belongs to EasyEDADesign."""

    source: Project
    member_path: Path | None = None
    _manifest: bytes = field(init=False, repr=False, compare=False)

    _candidate: bytes | None = field(
        default=None, init=False, repr=False, compare=False
    )
    _draft: Draft | None = field(default=None, init=False, repr=False, compare=False)
    _owner: EasyEDADesign | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def _fork(self) -> EasyEDAProject:
        project = type(self)(self.source._fork_saved(), self.member_path)
        object.__setattr__(project, "_draft", self._draft)
        object.__setattr__(project, "_candidate", self._candidate)
        return project

    def _bind(self, owner: EasyEDADesign) -> None:
        if self._owner is not None:
            raise ValueError("Project is already bound to a design")
        object.__setattr__(self, "_owner", owner)

    def _design(self) -> EasyEDADesign:
        from .easyeda_design import EasyEDADesign

        if self._owner is None:
            return EasyEDADesign(self)
        self._owner._ensure_open()
        return self._owner

    @property
    def pcb(self) -> EasyEDAPcb | None:
        """Selected board document. Ambiguous standalone projects require a design."""
        return self._design().pcb

    @property
    def schematic(self) -> EasyEDASchematic | None:
        """Top page of this project's selected design."""
        return self._design().top_schematic

    @property
    def net_settings(self) -> dict[str, dict] | None:
        """Saved native NET bodies keyed by their literal names."""
        board = self.pcb
        if board is None:
            return None
        result = {}
        for a in board._document.of("NET"):
            kind, name = decode(a.key[2])
            if kind != "NET" or name in result:
                raise ValueError(f"Conflicting net {a.location()}")
            result[name] = deepcopy(a.body)
        return result

    @property
    def board_design_settings(self) -> dict | None:
        """Detached native rules and selectors, with units identified by PCB.rules."""
        from .pcb import PCB

        if self.pcb is None:
            return None
        return deepcopy(PCB(self.source, self._design().board_uuid).rules())

    @classmethod
    def from_file(cls, path: Path | str) -> "EasyEDAProject":
        """Open one manifest or a member with exactly one enclosing manifest."""
        entry = Path(path).absolute()
        if sys.platform == "darwin" and entry.parts[1:2] in (("var",), ("tmp",)):
            alias = Path("/") / entry.parts[1]
            target = Path("private") / alias.name
            if alias.is_symlink() and alias.readlink() == target:
                entry = Path("/") / target / entry.relative_to(alias)
        if (
            ".." in entry.parts
            or entry.is_symlink()
            or any(folder.is_symlink() for folder in entry.parents)
        ):
            raise ValueError(f"Unsafe project entry {entry}")
        if not entry.is_file():
            raise FileNotFoundError(entry)
        member = None
        manifest = entry
        if entry.suffix != ".eprj3":
            if entry.suffix not in _MEMBER_KINDS:
                raise ValueError(
                    f"Expected an .eprj3 manifest or project member, got {entry}"
                )
            candidates = [p for parent in entry.parents for p in parent.glob("*.eprj3")]
            if len(candidates) != 1:
                raise ValueError(f"Expected one enclosing .eprj3 manifest for {entry}")
            manifest = candidates[0]
            member = entry.resolve(strict=True)
        try:
            return cls(Project.read(manifest), member)
        except KeyError as exc:
            raise ValueError(f"Broken project reference {exc} in {manifest}") from exc

    def __post_init__(self) -> None:
        if self.source.duplicates:
            raise ValueError(f"Duplicate source record {self.source.duplicates[0]}")
        if self.member_path is not None:
            path = self.member_path
            name = path.relative_to(self.project_path.parent).as_posix()
            stream = self.source.streams.get(name)
            kind = _MEMBER_KINDS.get(path.suffix)
            if (
                not stream
                or not kind
                or not any(
                    self.source.documents[uid][0].kind == kind for uid in stream.active
                )
            ):
                raise ValueError(f"Unbound project member {path}")
        _validate_instances(self.source)
        # Project keeps the profile and config only. Preserve unknown manifest keys too.
        raw = self.project_path.read_bytes()
        if sha256(raw).hexdigest() != self.source.files[self.project_path.name]:
            raise ValueError("Manifest changed during project load")
        object.__setattr__(self, "_manifest", raw)

    @property
    def project_path(self) -> Path:
        return self.source.manifest

    @property
    def directory(self) -> Path:
        return self.project_path.parent

    @classmethod
    def create(
        cls,
        name: str,
        directory: Path | str | None,
        *,
        project_path: Path | str | None = None,
    ) -> "EasyEDAProject":
        """Start a private folder project. write_project publishes to a new directory."""
        from .project_builder import create

        if not name:
            raise ValueError("project name must not be empty")
        return create(cls, name, directory, project_path)

    def add_schematic(
        self,
        *,
        sheet_name: str | None = None,
        page_size: str = "A4",
        revision: str = "",
        company: str = "",
        date: str = "",
        comments: list[str] | None = None,
    ) -> "EasyEDASchematic":
        """Add a top-level page with a frame to a new project."""
        from .project_builder import add_page
        from .schematic_types import TitleBlock

        title = TitleBlock(
            sheet_name or self.name,
            date,
            revision,
            company,
            {i: v for i, v in enumerate(comments or (), 1) if v},
        )
        return add_page(self, page_size, title)

    def add_pcb(self, *, page_size: str = "A4") -> "EasyEDAPcb":
        """Create the first PCB of a new project, with two physical copper layers."""
        from .project_builder import add_board

        return add_board(self, page_size)

    def write_project(self, directory: Path | str | None = None) -> EasyEDAProjectFiles:
        """Publish a re-readable SDK candidate without overwriting any folder.

        Native verification and managed edits to existing documents use
        EasyEDADesign.save_copy separately.
        """
        from .transaction import publish_copy

        if directory is None and self._draft:
            directory = self._draft.destination
        if directory is None:
            raise ValueError("Choose a new project directory")
        owner = self._owner
        if owner is not None:
            owner.assert_current()
            if self._draft is None and owner._has_document_edits():
                raise ValueError(
                    "Save existing document edits separately with save_copy"
                )
            updates = owner.updates()
        else:
            updates = self._manifest_updates()
        rename = (
            owner._board_patch.rename_member
            if owner is not None and owner._board_patch is not None
            else None
        )
        path = publish_copy(
            self.project_path,
            directory,
            self.digest,
            updates,
            type(self).from_file,
            rename_member=rename,
        )

        def member(section):
            entries = self.source.profile.get(section, {})
            if len(entries) == 1:
                doc = self.source.documents[next(iter(entries))][0]
                source = doc.atoms[0].path
                return path.parent / (
                    rename[1] if rename and rename[0] == source else source
                )
            return None

        return EasyEDAProjectFiles(path.parent, path, member("sheets"), member("pcbs"))

    def _manifest_updates(self) -> dict[str, bytes]:
        if self._candidate is None:
            return {}
        return {self.project_path.name: self._candidate}

    def _stage(self, data: dict[str, Any]) -> None:
        if self._owner:
            self._owner.assert_current()
            if self._draft is None and self._owner._has_document_edits():
                raise ValueError(
                    "Cannot combine saved document edits and manifest edits"
                )
            if self._owner._board_patch is not None:
                raise ValueError("Cannot combine manifest and board property edits")
        elif inventory(self.directory) != self.source.files:
            raise ValueError("Stale project")
        from .project_builder import manifest_bytes

        if self._draft or self._manifest == manifest_bytes(decode(self._manifest)):
            raw = manifest_bytes(data)
        else:
            raw = self._patch_manifest(data)
        if decode(raw) != data:
            raise ValueError("Expected JSON-compatible project data")
        object.__setattr__(self, "_candidate", None if raw == self._manifest else raw)

    def _patch_manifest(self, data):
        from .transaction import _replace_fields

        original = self._manifest.decode("utf-8")
        start = len(original) - len(original.lstrip("\ufeff \t\n\r"))
        return _replace_fields(original, start, decode(self._manifest), data).encode()

    @property
    def raw(self) -> dict[str, Any]:
        """Detached manifest. Use set_path to stage changes."""
        return self.to_json()

    def to_text(self) -> str:
        return (self._candidate or self._manifest).decode("utf-8-sig")

    def set_path(self, dotted_key: str, value: Any) -> None:
        """Set manifest metadata. Folder topology and identity remain protected."""
        if not dotted_key:
            raise ValueError("dotted_key must not be empty")
        parts = dotted_key.split(".")
        if parts[0] in _PROTECTED:
            raise ValueError(f"Reserved project field {parts[0]}")
        node = data = self.to_json()
        for key in parts[:-1]:
            node = node.setdefault(key, {})
            if not isinstance(node, dict):
                raise TypeError(f"cannot descend into non-dict at {key!r}")
        node[parts[-1]] = value
        self._stage(data)

    @property
    def bus_aliases(self) -> dict[str, list[str]]:
        """Read explicit alias metadata only. Does not infer electrical connectivity."""
        aliases = self.get_path("schematic.bus_aliases")
        if not isinstance(aliases, dict):
            return {}
        return {
            name.strip(): [v.strip() for v in rows if isinstance(v, str) and v.strip()]
            for name, rows in aliases.items()
            if name.strip() and isinstance(rows, list)
        }

    def set_text_variable(self, name: str, value: str) -> None:
        key = str(name)
        data = self.to_json()
        variables = data.setdefault("text_variables", {})
        if not isinstance(variables, dict):
            raise TypeError("Source text_variables must be an object")
        variables[key] = str(value)
        self._stage(data)

    def remove_text_variable(self, name: str) -> bool:
        key = str(name)
        data = self.to_json()
        variables = data.get("text_variables")
        if not isinstance(variables, dict) or key not in variables:
            return False
        del variables[key]
        self._stage(data)
        return True

    def _catalog(self) -> list:
        schematic = self.get_path("schematic", {})
        if not isinstance(schematic, dict):
            raise TypeError("Expected a schematic object")
        entries = schematic.get("variants", [])
        if not isinstance(entries, list):
            raise TypeError("Expected a project variant list")
        return entries

    @property
    def variants(self) -> list[ProjectVariant]:
        """Project catalog only. External assembly overrides remain independent."""
        return [
            ProjectVariant.from_json_dict(entry)
            for entry in self._catalog()
            if isinstance(entry, dict)
        ]

    def get_variant(self, name: str) -> ProjectVariant | None:
        return next((v for v in self.variants if v.name == name), None)

    def iter_variants(self) -> Iterator[ProjectVariant]:
        return iter(self.variants)

    def add_variant(self, name: str, description: str | None = None) -> ProjectVariant:
        if not name:
            raise ValueError("variant name must not be empty")
        self._check_duplicate(name)
        entry = {"name": name}
        if description is not None:
            entry["description"] = description
        self.set_path("schematic.variants", [*self._catalog(), entry])
        return ProjectVariant.from_json_dict(entry)

    def _check_duplicate(self, name):
        if self.get_variant(name) is not None:
            raise ValueError(f"variant {name!r} already exists")

    def rename_variant(self, old_name: str, new_name: str) -> bool:
        if not new_name:
            raise ValueError("new_name must not be empty")
        self._check_duplicate(new_name)
        entries = self._catalog()
        for item in entries:
            if isinstance(item, dict) and item.get("name") == old_name:
                item["name"] = new_name
                self.set_path("schematic.variants", entries)
                return True
        return False

    def remove_variant(self, name: str) -> ProjectVariant | None:
        entries = self._catalog()
        for index, item in enumerate(entries):
            if isinstance(item, dict) and item.get("name") == name:
                entries.pop(index)
                self.set_path("schematic.variants", entries)
                return ProjectVariant.from_json_dict(item)
        return None

    def to_json(self) -> dict[str, Any]:
        """Return a detached copy of the current EPRJ3 manifest."""
        return decode(self._candidate or self._manifest)

    def get_path(self, dotted_key: str, default: Any = None) -> Any:
        node = self.to_json()
        for part in dotted_key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def exact_source_text_variables(self) -> tuple[tuple[str, str], ...]:
        """Only explicit manifest strings. Exclude derived names and page overrides."""
        entries = self.get_path("text_variables", {})
        if not isinstance(entries, dict):
            raise TypeError("Source text_variables must be an object")
        if any(not key for key in entries):
            raise ValueError("Source text variable names must be nonempty strings")
        if any(not isinstance(value, str) for value in entries.values()):
            raise TypeError("Source text variable values must be strings")
        return tuple(entries.items())

    def top_level_sheets(self) -> list[tuple[str, str]]:
        """Relative member filenames and page titles across all boards."""
        if not self.source.profile.get("sheets"):
            return []
        from .schematic import Schematic

        result = []
        titles = self.source.profile["sheets"]
        for board in self.source.boards.values():
            if board.sheets:
                pages = Schematic(self.source, board.uuid).pages.values()
                roots = [p.document for p in pages if not p.parent]
                for doc in sorted(roots, key=lambda d: titles[d.uuid].get("zIndex", 0)):
                    result.append(
                        (doc.atoms[0].path, titles[doc.uuid].get("title") or doc.uuid)
                    )
        return result

    def root_sheet_name(
        self,
        root_schematic_file: str,
        *,
        project_name: str | None = None,
        file_exists: Callable[[str], bool] | None = None,
    ) -> str:
        """Resolve an EasyEDA page title using project-relative slash-separated paths."""

        def key(name):
            return Path(str(name).replace("\\", "/")).as_posix()

        root = key(root_schematic_file)
        sheets = self.top_level_sheets()

        def exists(name):
            return (
                name in self.source.files if file_exists is None else file_exists(name)
            )

        fallback = project_name if project_name is not None else self.name
        default_file = fallback + ".esch2"
        for filename, title in sheets or [(default_file, fallback)]:
            if not exists(filename) and exists(default_file):
                filename, title = default_file, fallback
            if key(filename) == root:
                return title
        return "Root"

    @property
    def digest(self) -> str:
        return self.source.digest

    @property
    def name(self) -> str:
        return self.project_path.stem

    @property
    def text_variables(self) -> dict[str, str]:
        """Return the filename and explicit project variables as a detached mapping.

        Use Schematic.variables(instance) for board, page and title block
        definitions, including instance overrides of the project name.
        """
        entries = self.get_path("text_variables", {})
        if not isinstance(entries, dict):
            raise TypeError("Source text_variables must be an object")
        return {
            "@Project Name": self.name,
            **{key: str(value or "") for key, value in entries.items()},
        }

    def get_text_variable(self, name: str, default: str = "") -> str:
        return self.text_variables.get(str(name), default)


def _validate_instances(source: Project) -> None:
    roots = {
        uid.split("_$", 1)[0]
        for uid, docs in source.documents.items()
        if docs[0].kind == "INSTANCE"
    }
    if roots:
        from .schematic import Schematic

        schematics = source.profile.get("schematics", {})
        if missing := roots.difference(schematics):
            raise ValueError(f"Unknown instance roots {sorted(missing)}")
        for board in {schematics[uid]["board"] for uid in roots}:
            Schematic(source, board)
