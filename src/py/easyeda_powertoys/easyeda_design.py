"""A saved board and its documents, bound to one version of a folder project.

Adapted from kicad_design.py and kicad_schematic_occurrence.py at c85d679c8de4bbba2abe9d966185f7d45cc93556.
Copyright (c) 2026 Wavenumber LLC, MIT License (see LICENSE).
"""

# Preserve upstream public Optional and forward-reference spelling for introspection.
# ruff: noqa: UP037, UP045
from __future__ import annotations

from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from .design_json import EasyEDACompiledSchematicGraph
    from .easyeda_pcb import EasyEDAPcb
    from .easyeda_schematic import EasyEDASchematic, EasyEDASchematicInstance
    from .netlist import EasyEDANet, EasyEDANetlist, EasyEDANetlistComponent

from .easyeda_project import EasyEDAProject
from .eprj3 import Document, inventory
from .object_collection import EasyEDAObjectCollection


class AmbiguousLookupError(ValueError):
    """A lookup matched more than one source occurrence."""

    def __init__(self, message: str, sources=()):
        super().__init__(message)
        self.sources = tuple(sources)


class StaleDesignError(ValueError):
    """The saved project changed since this design was read."""


@dataclass(frozen=True)
class SourceLocation:
    path: Path
    line: int
    board_uuid: str
    document_uuid: str
    digest: str
    record_id: str | None = None
    instance_path: str | None = None
    part_index: int | None = None


@dataclass(frozen=True)
class DesignDiagnostic:
    code: str
    message: str
    source_path: Path | None


def _sheet_key(value: str) -> str:
    return str(value).strip().strip("/")


def _occurrence(instances, reference):
    """Never choose between repeated human page names without an occurrence ID."""
    if not isinstance(reference, str):
        return next(
            (
                i
                for i in instances
                if i.schematic is reference.schematic
                and i.sheet_instance_path == reference.sheet_instance_path
                and i.sheet_path_uuids == reference.sheet_path_uuids
            ),
            None,
        )
    key = _sheet_key(reference)
    named = []
    for i in instances:
        if i.sheet_instance_path and _sheet_key(i.sheet_instance_path) == key:
            return i
        if _sheet_key(i.sheet_path) == key:
            named.append(i)
    if len(named) > 1:
        raise AmbiguousLookupError(
            f"Ambiguous sheet path {reference!r}",
            [i.sheet_instance_path for i in named],
        )
    return named[0] if named else None


def _detached_instances(root: EasyEDASchematic) -> Iterator[EasyEDASchematicInstance]:
    """Walk explicit in-memory sub_schematics links, retaining reused children."""
    from dataclasses import replace

    from .easyeda_schematic import EasyEDASchematicInstance

    result = []

    def walk(page, parent, symbol, ancestors):
        name = page.source_path.stem if page.source_path else "root"
        human = ids = "/"
        path = f"/{page.uuid}" if page.uuid else None
        placements = page.sheet_instances
        if symbol is not None:
            name = symbol.sheet_name or symbol.sheet_file
            human = parent.sheet_path + name.strip("/") + "/"
            ids = (
                parent.sheet_path_uuids
                + (symbol.uuid or symbol.sheet_file).strip("/")
                + "/"
            )
            path = (
                f"{parent.sheet_instance_path}/{symbol.uuid}"
                if parent.sheet_instance_path and symbol.uuid
                else None
            )
            placements = symbol.instances
        index = len(result) + 1
        numbers = {p.path: int(p.page) for p in placements if str(p.page).isdigit()}
        item = EasyEDASchematicInstance(
            index,
            numbers.get(path, next(iter(numbers.values()), index)),
            0,
            page,
            page.source_path,
            name,
            human,
            ids,
            path,
            symbol,
            symbol.uuid if symbol else "",
            symbol.sheet_file if symbol else "",
            parent.sheet_path if parent else None,
            parent.sheet_path_uuids if parent else None,
            parent.sheet_instance_path if parent else None,
            parent is None,
        )
        result.append(item)
        for placement in page.sheets:
            child = page.sub_schematics.get(placement.sheet_file)
            if child is not None and id(child) not in ancestors:
                walk(child, item, placement, ancestors | {id(child)})

    walk(root, None, None, {id(root)})
    for row in result:
        yield replace(row, sheet_count=len(result))


class DesignDocument:
    """A document bound to its owner. UUID alone does not identify a candidate."""

    def __init__(self, design: EasyEDADesign, document: Document):
        self.design = design
        self._document = document
        head = document.atoms[0]
        self.source = SourceLocation(
            design.project_path.parent / head.path,
            head.line,
            design.board_uuid,
            document.uuid,
            design.version,
            head.key[2],
        )

    @property
    def uuid(self) -> str:
        return self.source.document_uuid

    @property
    def source_path(self) -> Path:
        return self.source.path


class EasyEDADesign:
    """One board in a saved EasyEDA Pro project. File reads never open the editor."""

    def __init__(
        self,
        project: Optional[EasyEDAProject] = None,
        schematics: list[EasyEDASchematic] | None = None,
        pcb_path: Optional[Path] = None,
        project_path: Optional[Path] = None,
        *,
        board: str | None = None,
        pcb: str | None = None,
    ) -> None:
        self._edits = {}
        self._board_patch = None
        self._pcb_property_scope = "native"
        self._patch = None
        if project_path is not None:
            if Path(project_path).suffix != ".eprj3":
                raise ValueError("Expected an .eprj3 project")
            if project is None:
                project = EasyEDAProject.from_file(project_path)
            elif project.project_path != Path(project_path).resolve():
                raise ValueError("Mismatched project path")
        if pcb_path is not None:
            if Path(pcb_path).suffix != ".epcb2":
                raise ValueError("Expected an .epcb2 PCB")
            if project is None:
                project = EasyEDAProject.from_file(pcb_path)
        if project is not None and schematics:
            raise ValueError("Native projects own their page definitions")
        if project is not None and project._owner is not None:
            project = project._fork()
        self.project: Optional[EasyEDAProject] = project
        self._model = None
        self._schematic_edit = None
        self._netlist = None
        self.board_uuid: str | None = None
        self._pcb: DesignDocument | None = None
        self._sheets: list[DesignDocument] = []
        if project is None:
            if board is not None or pcb is not None:
                raise ValueError("Board or PCB selection requires a project")
            for page in schematics or ():
                self.add_schematic(page)
            return
        source = project.source
        if board is not None and board not in source.boards:
            raise ValueError(f"Unknown board UUID {board}")
        owner = source.board(board)
        self.board_uuid = owner.uuid
        if len(owner.pcbs) > 1 and pcb is None:
            raise ValueError(f"Select PCB UUID on board {owner.uuid}")
        selected = next((d for d in owner.pcbs if pcb is None or d.uuid == pcb), None)
        if pcb is not None and selected is None:
            raise ValueError(f"Unknown PCB {pcb} on board {owner.uuid}")
        if project.member_path:
            member = project.member_path.relative_to(
                project.project_path.parent
            ).as_posix()
            docs = source.streams[member].active
            if member.endswith(".epcb2") and (
                selected is None or selected.uuid not in docs
            ):
                raise ValueError("Selected PCB does not own this member")
            if member.endswith(".esch2") and not any(
                s.uuid in docs for s in owner.sheets
            ):
                raise ValueError("Selected board does not own this sheet")
            if member.endswith((".ecfg", ".eins")) and not any(
                source.profile.get("schematics", {})
                .get(uid.split("_$")[0], {})
                .get("board")
                == owner.uuid
                for uid, rows in docs.items()
                if rows[0].body["docType"]
                == ("SCH" if member.endswith(".ecfg") else "INSTANCE")
            ):
                raise ValueError("Selected board does not own this schematic")
        if pcb_path is not None and (
            selected is None
            or project.directory / selected.atoms[0].path != Path(pcb_path).resolve()
        ):
            raise ValueError("Mismatched PCB path")
        if selected:
            from .easyeda_pcb import EasyEDAPcb

            self._pcb = EasyEDAPcb._bind(self, selected)
        nested = {
            step.split("~")[0]
            for uid, docs in source.documents.items()
            if docs[0].kind == "INSTANCE"
            for step in uid.split("_$")[2:]
        }
        sheets = source.profile.get("sheets", {})
        for sheet in sorted(
            owner.sheets,
            key=lambda d: (d.uuid in nested, sheets[d.uuid].get("zIndex", 0)),
        ):
            from .easyeda_schematic import EasyEDASchematic

            self._sheets.append(EasyEDASchematic._bind(self, sheet))
        project._bind(self)

    @classmethod
    def from_file(
        cls, path: Path | str, *, board: str | None = None, pcb: str | None = None
    ) -> "EasyEDADesign":
        """Read a manifest or linked member. Select ambiguous targets by native UUID."""
        return cls(EasyEDAProject.from_file(path), board=board, pcb=pcb)

    @classmethod
    def from_project_file(cls, path: Path | str) -> "EasyEDADesign":
        if Path(path).suffix != ".eprj3":
            raise ValueError("Expected an .eprj3 project")
        return cls.from_file(path)

    @classmethod
    def from_pcb_file(cls, path: Path | str) -> "EasyEDADesign":
        """Load a saved PCB together with its owning project and linked pages."""
        if Path(path).suffix != ".epcb2":
            raise ValueError("Expected an .epcb2 PCB")
        return cls.from_file(path)

    @classmethod
    def from_schematic_file(cls, path: Path | str) -> "EasyEDADesign":
        """Load the board owning an EasyEDA schematic, page or instance overlay."""
        if Path(path).suffix not in {".ecfg", ".esch2", ".eins"}:
            raise ValueError("Expected an EasyEDA schematic member")
        return cls.from_file(path)

    @property
    def project_path(self) -> Path | None:
        return self.project.project_path if self.project else None

    @property
    def version(self) -> str | None:
        """Digest of the saved source directory, shared by forks until saved."""
        return self.project.digest if self.project else None

    @property
    def pcb(self) -> Optional["EasyEDAPcb"]:
        return self._pcb

    @property
    def pcb_path(self) -> Path | None:
        return self.pcb.source_path if self.pcb else None

    @property
    def schematics(self) -> EasyEDAObjectCollection[EasyEDASchematic]:
        return EasyEDAObjectCollection(self.iter_schematics, owner=self)

    @property
    def top_schematic(self) -> Optional["EasyEDASchematic"]:
        return self._sheets[0] if self._sheets else None

    @property
    def text_variables(self) -> dict[str, str]:
        return dict(self.project.text_variables) if self.project else {}

    def add_schematic(self, schematic: "EasyEDASchematic") -> "EasyEDASchematic":
        """Append a detached definition or restore a page removed from this draft."""
        from .easyeda_schematic import EasyEDASchematic

        self._ensure_open()
        if not isinstance(schematic, EasyEDASchematic):
            raise TypeError("Expected EasyEDASchematic")
        if self.project is not None:
            from .project_builder import restore_page

            return restore_page(self, schematic)
        self._sheets.append(schematic)
        self._netlist = self._model = None
        return schematic

    def remove_schematic(self, schematic: "EasyEDASchematic") -> bool:
        """Remove by identity. A saved hierarchy cannot silently lose a definition."""
        self._ensure_open()
        for index, page in enumerate(self._sheets):
            if page is schematic:
                if self.project is not None:
                    from .project_builder import remove_page

                    remove_page(self, page)
                    return True
                del self._sheets[index]
                self._netlist = self._model = None
                return True
        return False

    def iter_schematics(self) -> Iterator["EasyEDASchematic"]:
        if self.project is None:
            yield from self._sheets
            return
        from .easyeda_schematic import _definitions

        yield from _definitions(self)

    def iter_objects(self, *, include_pcb: bool = True) -> Iterator[object]:
        if self.project is not None:
            yield self.project
        yield from self.iter_schematics()
        if include_pcb and self.pcb is not None:
            yield self.pcb

    @property
    def objects(self):
        return EasyEDAObjectCollection(self.iter_objects, owner=self)

    def _schematic_model(self):
        if self._schematic_edit is not None:
            return self._schematic_edit.model
        if self.top_schematic is None:
            raise ValueError("This design has no top schematic")
        if self.project is None:
            raise ValueError(
                "A native project is required to compile detached schematics"
            )
        if self._model is None:
            from .schematic import Schematic

            self._model = Schematic(self.project.source, self.board_uuid)
        return self._model

    def iter_schematic_instances(self) -> Iterator[EasyEDASchematicInstance]:
        if self.top_schematic is not None:
            from .easyeda_schematic import instances

            if self.project is None:
                if self.top_schematic.design is None:
                    yield from _detached_instances(self.top_schematic)
                else:
                    yield from self.top_schematic.design.schematic_instances_for(
                        self.top_schematic
                    )
                return
            yield from instances(self)

    def schematic_instances(self) -> list[EasyEDASchematicInstance]:
        return list(self.iter_schematic_instances())

    def find_schematic_instances(
        self,
        *,
        schematic: Optional["EasyEDASchematic"] = None,
        source_path: Path | str | None = None,
        sheet_path: str | None = None,
        sheet_instance_path: str | None = None,
        sheet_name: str | None = None,
    ) -> list[EasyEDASchematicInstance]:
        """Match definitions by identity and occurrences by independent path filters."""
        source = str(Path(source_path).resolve()) if source_path is not None else None
        path = _sheet_key(sheet_path) if sheet_path is not None else None
        native = (
            _sheet_key(sheet_instance_path)
            if sheet_instance_path and sheet_instance_path.strip()
            else None
        )
        return [
            i
            for i in self.iter_schematic_instances()
            if (schematic is None or schematic is i.schematic)
            and (source is None or source == i.source_key)
            and (path is None or path == _sheet_key(i.sheet_path))
            and (native is None or native == _sheet_key(i.sheet_instance_path))
            and (sheet_name is None or sheet_name == i.sheet_name)
        ]

    def schematic_instances_for(
        self, schematic_or_path: "EasyEDASchematic | Path | str"
    ) -> list[EasyEDASchematicInstance]:
        if isinstance(schematic_or_path, (Path, str)):
            return self.find_schematic_instances(source_path=schematic_or_path)
        return self.find_schematic_instances(schematic=schematic_or_path)

    def child_schematic_instances(
        self, instance_or_sheet_path: EasyEDASchematicInstance | str
    ) -> list[EasyEDASchematicInstance]:
        instances = self.schematic_instances()
        parent = _occurrence(instances, instance_or_sheet_path)
        if parent is None:
            return []
        return [
            i
            for i in instances
            if not i.is_top_level
            and (
                i.parent_sheet_instance_path == parent.sheet_instance_path
                if parent.sheet_instance_path is not None
                else i.parent_sheet_path_uuids == parent.sheet_path_uuids
            )
        ]

    def parent_schematic_instance(
        self, instance_or_sheet_path: EasyEDASchematicInstance | str
    ) -> EasyEDASchematicInstance | None:
        instances = self.schematic_instances()
        child = _occurrence(instances, instance_or_sheet_path)
        if child is None or child.is_top_level:
            return None
        if child.parent_sheet_instance_path is None:
            return next(
                (
                    row
                    for row in instances
                    if row.sheet_path_uuids == child.parent_sheet_path_uuids
                ),
                None,
            )
        return next(
            i
            for i in instances
            if i.sheet_instance_path == child.parent_sheet_instance_path
        )

    @property
    def root_sheet_name(self) -> str:
        """Title of the selected board's first root page."""
        if self.top_schematic is None:
            return "Root"
        if self.project is None:
            title = self.top_schematic.title_block
            return title.title if title and title.title else "Root"
        uid = self.top_schematic.uuid
        return self.project.source.profile["sheets"][uid].get("title") or uid

    def schematic_diagnostics(self) -> list:
        """Report deferred hierarchy failures. Invalid manifest links fail on load."""
        self._ensure_open()
        try:
            self.schematic_instances()
        except (ValueError, KeyError) as exc:
            return [
                DesignDiagnostic(
                    "schematic_not_loaded", str(exc), self.top_schematic.source_path
                )
            ]
        return []

    def netlist_diagnostics(self) -> list:
        """Keep compiler findings available even when connectivity cannot be built."""
        self._ensure_open()
        try:
            return list(self.to_netlist().diagnostics)
        except (ValueError, KeyError) as exc:
            path = self.top_schematic.source_path if self.top_schematic else None
            return [DesignDiagnostic("connectivity_not_compiled", str(exc), path)]

    def to_netlist_and_graph(
        self,
    ) -> tuple[EasyEDANetlist, EasyEDACompiledSchematicGraph]:
        """Return the cached logical netlist and its EasyEDA schematic graph."""
        from .design_json import EasyEDACompiledSchematicGraph
        from .netlist import _logical_graph, compile_netlist

        self._ensure_open()
        graph = _logical_graph(self._schematic_model())
        if self._netlist is None:
            self._netlist = compile_netlist(self, _graph=graph)
        return self._netlist, EasyEDACompiledSchematicGraph(graph)

    def to_netlist_json(self) -> dict:
        from .design_json import netlist_json

        self._ensure_open()
        return netlist_json(self.to_netlist())

    def to_json(
        self, include_indexes: bool = True, *, include_pcb: bool = True
    ) -> dict:
        """Export EasyEDA logical connectivity and optional PCB placement metadata."""
        from .design_json import design_json

        return design_json(
            self, include_indexes=include_indexes, include_pcb=include_pcb
        )

    def to_json_text(
        self, *, include_indexes: bool = True, include_pcb: bool = True, indent: int = 2
    ) -> str:
        import json

        return (
            json.dumps(
                self.to_json(include_indexes, include_pcb=include_pcb),
                ensure_ascii=False,
                indent=indent,
                allow_nan=False,
            )
            + "\n"
        )

    def save_json(
        self,
        path: Path | str,
        *,
        include_indexes: bool = True,
        include_pcb: bool = True,
        indent: int = 2,
    ) -> None:
        """Create one new JSON file outside this project without overwriting a file."""
        self._ensure_open()
        target = Path(path)
        output = target.parent.resolve(strict=True) / target.name
        if self.project is not None:
            root = self.project.directory.resolve(strict=True)
            if any(root.samefile(parent) for parent in output.parents):
                raise ValueError("JSON output must be outside the source project")
        text = self.to_json_text(
            include_indexes=include_indexes, include_pcb=include_pcb, indent=indent
        )
        with output.open("x", encoding="utf-8") as stream:
            stream.write(text)

    def to_pcb_svg(self, **kwargs) -> str:
        self._ensure_open()
        if self.pcb is None:
            raise ValueError("design has no PCB loaded or associated")
        return self.pcb.to_svg(**kwargs)

    def to_netlist(self) -> "EasyEDANetlist":
        if self._netlist is None:
            self._schematic_model()
            from .netlist import compile_netlist

            self._netlist = compile_netlist(self)
        return self._netlist

    def refresh_netlist(self) -> "EasyEDANetlist":
        """Discard both levels of the cache, including after failed compilation."""
        if self.project is not None:
            for sheet in self._sheets:
                sheet._invalidate()
        self._netlist = self._model = None
        return self.to_netlist()

    @cached_property
    def library(self):
        """Embedded library definitions and their exact project revision."""
        from .easyeda_library import EasyEDALibrary

        if self.project is None:
            raise ValueError("A saved project is required")
        return EasyEDALibrary(self.project.source)

    def constraints(self, **options):
        """Resolve assembly, fixed placements and allowed nets from this revision."""
        from .constraints import Constraints

        if self.pcb is None:
            raise ValueError("Constraints require a PCB")
        return Constraints(self.project.source, self.board_uuid, **options)

    def connections(self):
        """Join each terminal to its placement, physical pads and routing."""
        from .netlist import connections

        return connections(self)

    def get_net(self, name: str) -> Optional["EasyEDANet"]:
        return self.to_netlist().get_net(name)

    def get_component(self, reference: str) -> Optional["EasyEDANetlistComponent"]:
        return self.to_netlist().get_component(reference)

    def linked_properties(
        self,
        refs,
        *,
        expected_digest,
        set_props=None,
        delete=(),
        expected=None,
        instance=None,
    ):
        """Prepare a separate atomic schematic and PCB edit on a clean snapshot."""
        from .linked import linked_properties

        self.assert_current()
        if self._has_document_edits() or self.project._candidate is not None:
            raise ValueError("Linked edits require a clean candidate")
        return linked_properties(
            self.project.source,
            refs,
            board=self.board_uuid,
            instance=instance,
            expected_digest=expected_digest,
            set_props=set_props,
            delete=delete,
            expected=expected,
        )

    def _change_property(self, fp, name, value):
        from dataclasses import replace

        from .footprint import _properties
        from .pcb import PCB

        if self.pcb._geometry is not None or self._board_patch is not None:
            raise ValueError(
                "Use a separate candidate for geometry and attribute edits"
            )
        if fp._pcb is not self.pcb or not any(f is fp for f in self.pcb.footprints):
            raise ValueError("Detached footprint")
        if fp._atom.body.get("locked"):
            raise TypeError(f"Locked footprint at {fp.source}")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Expected a property name")
        if name in {"DNP", "Add into BOM"}:
            raise ValueError("Use an assembly variant for protected flags")
        if not hasattr(self, "_writer"):
            self._writer = PCB(self.project.source, self.board_uuid)
        ref = fp.get_property("Reference")
        attrs = self.pcb._footprint_attrs[fp.uuid]
        if self._writer.parts[ref.upper()] is not fp._atom:
            raise ValueError("Footprint identity changed")
        edits = self._edits.copy()
        key = (ref, name)
        if name not in attrs and fp.get_property_object(name) and key not in edits:
            raise ValueError(
                f"Editing inherited or protected field {name} requires an instance attribute"
            )
        if value is None and name not in attrs:
            edits.pop(key)
        else:
            changes = self._writer._property_changes(
                [ref],
                expected_digest=self.version,
                set_props={name: value} if value is not None else None,
                delete=[name] if value is None else (),
            )
            if changes:
                edits[key] = changes[0]
            else:
                edits.pop(key, None)
        overlay = attrs.copy()
        for (owner, field), (old, body) in edits.items():
            if owner != ref:
                continue
            if body is None:
                overlay.pop(field)
            elif old:
                overlay[field] = replace(old, body=body)
            else:
                overlay[field] = replace(
                    attrs["Designator"], header={"type": "ATTR"}, body=body, line=0
                )
        fp.properties, fp.attr = _properties(fp, overlay)
        self._edits = edits
        self._patch = None

    def _has_document_edits(self) -> bool:
        return bool(
            self._edits
            or self._board_patch is not None
            or self._schematic_edit is not None
            or getattr(self.pcb, "_geometry", None)
        )

    def _compile(self):
        if self._board_patch is not None:
            if (
                self._edits
                or self._schematic_edit is not None
                or self.pcb._geometry is not None
            ):
                raise ValueError("Use a separate candidate for board metadata")
            return self._board_patch
        if self.pcb is not None and self.pcb._geometry is not None:
            from .candidate import GeometryEdit

            self.pcb._check_insertions()
            return GeometryEdit(self.pcb)
        if self._patch is None and self._edits:
            self._patch = self._writer._edit(list(self._edits.values()))
        return self._patch

    def preview(self):
        """Return independent source addresses, expected fields and proposed values."""
        self.assert_current()
        plan = self._compile()
        result = (
            plan.preview()
            if plan
            else {"baseline": self.version, "actions": [], "status": "no_changes"}
        )
        if self._schematic_edit is not None:
            result["schematic_actions"] = self._schematic_edit.preview()["actions"]
            if result["schematic_actions"]:
                result["status"] = "planned"
                if self.pcb is not None and any(
                    a["owner"]["type"] == "COMPONENT"
                    and (a["delete"] or "value" in a["set"])
                    for a in result["schematic_actions"]
                ):
                    result["warnings"] = ["PCB_PROPERTIES_NOT_UPDATED"]
        if self.project._candidate is not None:
            from hashlib import sha256

            result["status"] = "planned"
            result["project_actions"] = [
                {
                    "path": self.project_path.name,
                    "before": self.project.source.files[self.project_path.name],
                    "after": sha256(self.project._candidate).hexdigest(),
                }
            ]
        return result

    def diff(self, other=None):
        """Show changed actions relative to the saved project or a sibling candidate."""

        def rows(owner):
            p = owner.preview()
            return (
                p["actions"]
                + p.get("schematic_actions", [])
                + p.get("project_actions", [])
            )

        here = rows(self)
        if other is None:
            return here
        if (self.version, self.board_uuid, getattr(self.pcb, "uuid", None)) != (
            other.version,
            other.board_uuid,
            getattr(other.pcb, "uuid", None),
        ):
            raise ValueError("Candidates require a common baseline")

        def index(rows):
            return {
                ("sheet", a["instance"], a["document"], a["owner"]["id"], a["key"])
                if "instance" in a
                else ("manifest", a["path"])
                if "after" in a and "document" not in a
                else ("board", a["path"], a["document"], a["type"], a["id"]): a
                for a in rows
            }

        left, right = index(here), index(rows(other))
        return [
            {"before": right.get(k), "after": left.get(k)}
            for k in sorted(left.keys() | right.keys())
            if left.get(k) != right.get(k)
        ]

    def updates(self) -> dict[str, bytes]:
        """Return lossless changed members after verifying the source folder."""
        self.assert_current()
        plan = self._compile()
        updates = plan.updates() if plan else {}
        if self._schematic_edit is not None:
            other = self._schematic_edit.updates()
            if updates.keys() & other.keys():
                raise ValueError("Overlapping project changes")
            updates.update(other)
        manifest = self.project._manifest_updates()
        if manifest.keys() & updates.keys():
            raise ValueError("Overlapping manifest changes")
        updates.update(manifest)
        return updates

    def save_copy(
        self,
        destination,
        *,
        client,
        expected_digest: str,
        allow_properties=(),
        allow_board_properties=(),
        allow_schematic=(),
        allow_primitives=(),
        movable=(),
    ):
        """Publish to a new directory and report the verification level for this edit."""
        from .transaction import save_properties

        if self.version != expected_digest:
            raise StaleDesignError("Stale save digest")
        if self._board_patch is not None:
            self._compile()
            allowed = set(allow_board_properties)
            denied = [
                (kind, key)
                for kind, key in self._board_patch.changes
                if (("setting", key) if kind == "BOARD_SETTING" else key) not in allowed
            ]
            if denied:
                raise PermissionError(f"Unauthorized board metadata {denied}")
        if self.project and self.project._candidate is not None:
            raise ValueError(
                "Publish manifest changes separately with project.write_project"
            )
        if self._schematic_edit is not None:
            self.assert_current()
            from .transaction import CopyReceipt

            actions = self._schematic_edit.preview()["actions"]
            keys = {(a["instance"], a["owner"]["id"], a["key"]) for a in actions}
            if denied := keys - set(allow_schematic):
                raise PermissionError(f"Unauthorized schematic fields {sorted(denied)}")
            if self._edits or getattr(self.pcb, "_geometry", None):
                raise ValueError("Use linked_properties to update both sides together")
            if client is None:
                raise ValueError("A local client is required")
            health = client.doctor(native_only=True)
            if (
                health["mode"] != "HALF_OFFLINE"
                or not health["bridge"]["connected"]
                or health["bridge"].get("versionMatch") is not True
            ):
                raise ValueError("A matching HALF_OFFLINE client is required")
            path = self._schematic_edit.write_copy(destination, client=client)
            from .eprj3 import Project

            return CopyReceipt(
                path,
                self.version,
                Project.read(path).digest,
                self.board_uuid,
                getattr(self.pcb, "uuid", None),
                "schematic-format-and-connectivity",
                (),
                (),
            )
        if denied := self._edits.keys() - set(allow_properties):
            raise PermissionError(f"Unauthorized properties {sorted(denied)}")
        if self.pcb is not None and self.pcb._geometry is not None:
            self.assert_current()
            return self._compile().save_copy(
                destination, client, allow_primitives, movable
            )
        return save_properties(self, destination, client)

    _closed = False

    def _ensure_open(self):
        if self._closed:
            raise StaleDesignError("Closed design")

    def __enter__(self):
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def close(self) -> None:
        """Release the candidate and its caches at the end of a batch iteration.

        Discard unsaved changes and retire all document handles. Independent
        forks and previously materialized bytes remain available.
        """
        if self._closed:
            return
        self._closed = True
        if self._pcb is not None:
            self._pcb.__dict__.clear()
            self._pcb.design = self
        self._pcb = None
        self._sheets.clear()
        self.project = None
        self._model = self._netlist = self._patch = None
        self._edits.clear()
        self._board_patch = None
        self.__dict__.pop("_writer", None)
        self.__dict__.pop("library", None)
        self.__dict__.pop("_schematic_edit", None)

    def assert_current(self) -> None:
        """Refuse to edit stale snapshots. They remain available for inspection."""
        self._ensure_open()
        if self.project is None:
            raise ValueError("A saved project is required")
        if self._pcb is not None:
            self._pcb._check_drawings()
        if inventory(self.project.project_path.parent) != self.project.source.files:
            raise StaleDesignError(f"Changed project at {self.project_path}")

    def fork(self) -> EasyEDADesign:
        """Create an independent in-memory candidate from this saved version."""
        self.assert_current()
        if self._has_document_edits():
            return deepcopy(self)
        # Reuse saved bytes, never cached child handles or mutable source records.
        project = self.project._fork()
        branch = type(self)(
            project, board=self.board_uuid, pcb=self._pcb.uuid if self._pcb else None
        )
        if self._pcb:
            branch._pcb_property_scope = self._pcb_property_scope
            branch.pcb._allowed_nets = self._pcb._allowed_nets
            branch.pcb._allowed_ids = self._pcb._allowed_ids
            branch.pcb._movable = self._pcb._movable
            branch.pcb._absolute_paths = self._pcb._absolute_paths
            branch.pcb._report_names = deepcopy(self._pcb._report_names)
        return branch
