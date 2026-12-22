"""Plan the same property value change for linked schematic and PCB instances."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .eprj3 import Project, compact, decode
from .pcb import PCB
from .schematic import Schematic, SymbolKind
from .schematic_graph import compare_netlist, connection_key
from .transaction import publish_copy


@dataclass(frozen=True)
class LinkedProperties:
    manifest: Path
    baseline: str
    _plan: str
    _files: tuple[tuple[str, bytes], ...]

    _board: str
    _pcb: str

    def preview(self):
        return decode(self._plan)

    def updates(self):
        if Project.read(self.manifest).digest != self.baseline:
            raise ValueError("Stale project")
        return dict(self._files)

    def verify(self, project, report):
        selected = project.board(self._board)
        if (
            selected.pcb.uuid != self._pcb
            or report.get("pcb") != self._pcb
            or report.get("board") != selected.title
        ):
            raise ValueError("Mismatched linked PCB or Board")
        graph = Schematic(project, self._board).graph()
        result = compare_netlist(graph, report)
        if result["differences"]:
            raise ValueError("Schematic graph differs from native partitions")
        netlists = [
            report["pcbNetlist"],
            *(s["netlist"] for s in report["sheets"].values()),
        ]
        plan = self.preview()
        for ref, uid in plan["components"].items():
            for netlist in netlists:
                props = netlist["components"][uid]["props"]
                if (
                    props["Designator"] != ref
                    or any(props.get(k) != v for k, v in plan["set"].items())
                    or set(props).intersection(plan["delete"])
                ):
                    raise ValueError(f"Native linked property mismatch at {ref}")
        return result

    def write_copy(self, destination, *, client):
        from .native import validate_source

        health = client.doctor(native_only=True)
        if (
            health["mode"] != "HALF_OFFLINE"
            or not health["bridge"]["connected"]
            or health["bridge"].get("versionMatch") is not True
        ):
            raise ValueError("A matching HALF_OFFLINE client is required")
        before = connection_key(
            Schematic(Project.read(self.manifest), self._board).graph()
        )

        def validate(path):
            project = Project.read(path)
            for member in project.streams:
                validate_source(client, path.parent / member)
            if connection_key(Schematic(project, self._board).graph()) != before:
                raise ValueError("Linked property edit changed a connection")

        return publish_copy(
            self.manifest, destination, self.baseline, self.updates(), validate
        )


def linked_properties(
    project: Project,
    refs,
    *,
    expected_digest,
    set_props=None,
    delete=(),
    expected=None,
    board=None,
    instance=None,
):
    """Change values on both sides, requiring a unique identical component ID."""
    if project.digest != expected_digest:
        raise ValueError("Stale project")
    pcb = PCB(project, board)
    schematic = Schematic(project, board)
    if instance is not None and instance not in schematic.pages:
        raise ValueError(f"Unknown schematic instance {instance}")
    values = dict(set_props or {})
    remove = sorted(set(delete))
    links = {}
    names = [refs] if isinstance(refs, str) else list(refs)
    if not names or len({r.upper() for r in names}) != len(names):
        raise ValueError("Select unique designators")
    parts = [
        (page, c)
        for page in schematic.pages.values()
        for c in page.components.values()
        if c.kind == SymbolKind.PART
    ]
    for name in names:
        part = pcb.parts.get(name.upper())
        if part is None:
            raise ValueError(f"Missing PCB designator {name}")
        ref = pcb.attrs[part.key[2]]["Designator"].body["value"]
        uid = part.body.get("attrs", {}).get("Unique ID")
        matches = [
            (page, comp) for page, comp in parts if comp.uid == uid or comp.ref == ref
        ]
        if (
            not uid
            or len(matches) != 1
            or matches[0][1].ref != ref
            or matches[0][1].uid != uid
            or sum(
                p.body.get("attrs", {}).get("Unique ID") == uid
                for p in pcb.parts.values()
            )
            != 1
        ):
            raise ValueError(f"Ambiguous or mismatched linked identity for {ref}")
        page, comp = matches[0]
        if (
            instance is not None
            and page.path != instance
            or page.parent
            and not instance
        ):
            raise ValueError(f"Select the exact schematic instance for {ref}")
        attrs = pcb.attrs[part.key[2]]
        if ("Unique ID" in attrs and attrs["Unique ID"].body.get("value") != uid) or (
            not page.overlay
            and comp.record.body.get("attrs", {}).get("Unique ID", uid) != uid
        ):
            raise ValueError(f"Conflicting linked identity for {ref}")
        for key in set(values).union(remove):
            left, right = comp.attrs.get(key), attrs.get(key)
            if left and right and left.body.get("value") != right.body.get("value"):
                raise ValueError(
                    f"Linked property conflict for {ref}.{key} at {left.location()} and {right.location()}"
                )
        links[ref] = uid
    sch = schematic.edit(expected_digest=expected_digest)
    sch.properties(
        links, instance=instance, values=values, delete=remove, expected=expected
    )
    board = pcb.props(
        links,
        expected_digest=expected_digest,
        set_props=values,
        delete=remove,
        expected=expected,
    )
    updates = board.updates()
    sheets = sch.updates()
    if updates.keys() & sheets.keys():
        raise ValueError("Overlapping PCB and schematic edits")
    actions = board.preview()["actions"]
    operations = sch.preview()["actions"]
    plan = {
        "baseline": expected_digest,
        "actions": actions,
        "schematic_actions": operations,
        "components": links,
        "set": values,
        "delete": remove,
        "status": "planned" if actions or operations else "no_changes",
    }
    return LinkedProperties(
        project.manifest,
        expected_digest,
        compact(plan),
        tuple({**updates, **sheets}.items()),
        schematic.board.uuid,
        pcb.doc.uuid,
    )
