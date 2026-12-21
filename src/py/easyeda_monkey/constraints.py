"""Effective board permissions and assembly decisions for a saved revision."""

from __future__ import annotations

from dataclasses import dataclass

from .assembly import apply_variant, read_assembly
from .eprj3 import Project, compact, decode
from .pcb import PCB


@dataclass(frozen=True)
class Decision:
    ref: str
    record_id: str
    locked: bool
    blocked_by: tuple[str, ...]
    locked_properties: tuple[str, ...]
    fit: str
    fit_source: str
    bom_enabled: bool
    bom_source: str
    pose: tuple[float, float, float, int]

    @property
    def movable(self) -> bool:
        return not self.blocked_by

    @property
    def fitted(self) -> bool:
        return self.fit != "dnp"

    @property
    def bom(self) -> bool:
        return self.bom_enabled and self.fitted

    @property
    def placement(self) -> bool:
        """Machine placement. Manual fits remain in the review table only."""
        return self.fit == "smt"


def _select(values, known, label):
    if isinstance(values, str):
        raise ValueError(f"Expected a collection of {label}")  # noqa: TRY004
    items = tuple(values)
    result = frozenset(items)
    if len(items) != len(result):
        raise ValueError(f"duplicate {label}")
    if unknown := result - known:
        raise ValueError(f"Unknown {label} {sorted(unknown)}")
    return result


def _pose(atom):
    """Exact saved x, y in native mil, rotation in degrees and layer ID."""
    return tuple(atom.body[k] for k in ("x", "y", "angle", "layerId"))


def _artwork(doc):
    return {
        a.key: compact(a.body)
        for a in doc.atoms
        if a.key[1] in {"STRING", "POLY", "FILL", "LINE", "ARC", "REGION", "IMAGE"}
        and a.body.get("layerId") in {3, 4}
    }


class Constraints:
    """Bind selections to one board. An omitted scope allows all, an empty one none.

    Mechanical and fixed references are explicit project inputs. Native silk artwork
    is protected by default. External variants do not rewrite source attributes.
    """

    def __init__(
        self,
        project: Project,
        board=None,
        *,
        fixed=(),
        mechanical=(),
        movable=None,
        nets=None,
        variant=None,
        require_variant: str | None = None,
        expected_digest: str | None = None,
    ):
        if expected_digest is not None and expected_digest != project.digest:
            raise ValueError("Stale constraints digest")
        if require_variant is not None and (
            not isinstance(variant, dict) or variant.get("name") != require_variant
        ):
            raise ValueError(f"Required variant {require_variant}")
        pcb = PCB(project, board)
        self.digest = project.digest
        self.board = pcb.board.uuid
        self.pcb_uuid = pcb.doc.uuid
        raw = read_assembly(project, board)
        self.parts = raw if variant is None else apply_variant(raw, variant)
        self.variant = None if variant is None else variant["name"]
        refs = {p.ref for p in raw}
        fixed = _select(fixed, refs, "fixed references")
        mechanical = _select(mechanical, refs, "mechanical references")
        scope = (
            refs if movable is None else _select(movable, refs, "movable references")
        )
        known = frozenset(decode(a.key[2])[1] for a in pcb.doc.of("NET"))
        self.nets = known if nets is None else _select(nets, known, "nets")
        self.net_source = "board" if nets is None else "scope"
        self._art = _artwork(pcb.doc)
        self._decisions = {}
        self._protected = {}
        for p in self.parts:
            ref = p.ref
            a = pcb.parts[ref.upper()]
            uid = a.key[2]
            locked = a.body.get("locked", False)
            if type(locked) is not bool:
                raise ValueError(f"Invalid lock at {ref}")
            blocks = tuple(
                key
                for key, test in [
                    ("source lock", locked),
                    ("fixed", ref in fixed),
                    ("mechanical", ref in mechanical),
                    ("scope", ref not in scope),
                ]
                if test
            )
            attrs = pcb.attrs[uid]
            fields = tuple(k for k, t in attrs.items() if t.body.get("locked"))
            for k in fields:
                self._protected[ref, k] = compact(attrs[k].body)
            if p.fields.get("DNP", "no").lower() not in {
                "true",
                "yes",
                "1",
                "false",
                "no",
                "0",
            }:
                raise ValueError(f"Invalid DNP at {ref}")
            origin = "DNP" if "DNP" in p.fields else "footprint"
            self._decisions[ref] = Decision(
                ref,
                uid,
                locked,
                blocks,
                fields,
                p.fit,
                f"variant/{self.variant}" if variant is not None else origin,
                p.in_bom,
                "Add into BOM" if "Add into BOM" in p.fields else "default",
                _pose(a),
            )

    def __iter__(self):
        return iter(self._decisions.values())

    def __getitem__(self, ref: str) -> Decision:
        if ref not in self._decisions:
            raise ValueError(f"Unknown reference {ref}")
        return self._decisions[ref]

    def require_move(self, ref: str) -> Decision:
        row = self[ref]
        if not row.movable:
            raise ValueError(f"{ref} blocked by {', '.join(row.blocked_by)}")
        return row

    def require_property(self, ref: str, key: str) -> None:
        row = self[ref]
        if row.locked or key in row.locked_properties:
            raise ValueError(f"Locked {ref}.{key}")

    def require_net(self, name: str) -> str:
        if not name or name not in self.nets:
            raise ValueError(f"Net outside {self.net_source} selection {name!r}")
        return name

    def verify(self, project: Project) -> None:
        """Check a candidate against the frozen identities, locks, poses and artwork."""
        pcb = PCB(project, self.board)
        if pcb.doc.uuid != self.pcb_uuid or set(pcb.parts) != {
            r.ref.upper() for r in self
        }:
            raise ValueError("Changed PCB or references")
        for row in self:
            a = pcb.parts[row.ref.upper()]
            attrs = pcb.attrs[a.key[2]]
            if (
                a.key[2] != row.record_id
                or attrs["Designator"].body["value"] != row.ref
            ):
                raise ValueError(f"Changed identity {row.ref}")
            if a.body.get("locked", False) is not row.locked:
                raise ValueError(f"Changed lock {row.ref}")
            if not row.movable and _pose(a) != row.pose:
                raise ValueError(f"Changed protected pose {row.ref}")
            if {k for k, t in attrs.items() if t.body.get("locked")} != set(
                row.locked_properties
            ):
                raise ValueError(f"Changed property lock {row.ref}")
            for key in row.locked_properties:
                if compact(attrs[key].body) != self._protected[row.ref, key]:
                    raise ValueError(f"Changed locked property {row.ref}.{key}")
        if _artwork(pcb.doc) != self._art:
            raise ValueError("Changed protected silk artwork")
