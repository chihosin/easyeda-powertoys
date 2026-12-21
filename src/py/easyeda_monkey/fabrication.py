"""Scoped edits to library fabrication geometry and existing native rule records."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from shapely import Polygon

from .design import MIL, Design, finite, path_points, records, shape

if TYPE_CHECKING:
    from .easyeda_library import EasyEDAFootprint


def _library(board, refs):
    refs = set(refs)
    if not refs or not refs <= board.parts.keys():
        raise ValueError("Expected existing footprint users")
    lib = board.parts[next(iter(refs))][2]
    users = {ref for ref, (_, _, doc) in board.parts.items() if doc is lib}
    if refs != users:
        raise ValueError(f"Shared footprint, specify exactly {sorted(users)}")
    return lib


def _target(lib, number, local_id):
    matches = [
        (h["id"], r)
        for h, r in records(lib, "PAD")
        if r["num"] == number and (local_id is None or local_id == h["id"])
    ]
    if len(matches) != 1 or (not number and not local_id):
        raise ValueError("Select exactly one pad by number and local_id")
    return matches[0]


@dataclass(frozen=True)
class _PadProcessEdit:
    """One proposed pad change. Publishing reuses the native candidate checks."""

    _footprint: EasyEDAFootprint
    _number: str
    _local_id: str | None
    _options: tuple
    _refs: tuple[str, ...]

    @classmethod
    def create(cls, fp, number, local_id, options):
        users = fp.users
        refs = tuple(
            sorted(u.designator for u in users if u.kind == "PCB" and u.designator)
        )
        if (
            not refs
            or len(refs) != len(set(refs))
            or any(u.designator not in refs for u in users)
        ):
            raise ValueError(
                "Unsupported footprint users outside the selected placements"
            )
        if any(p.path.suffix not in {".epcb2", ".esch2"} for p in fp.copies):
            raise ValueError("Unsupported footprint embedding")
        inputs = tuple(
            (k, tuple(v) if isinstance(v, list) else v) for k, v in options.items()
        )
        edit = cls(fp, number, local_id, inputs, refs)
        board = edit.candidate()
        local, after = _target(board.docs[fp.uuid], number, local_id)
        before = next(a.body for a in fp._doc.of("PAD") if a.key[2] == local)
        if before == after:
            raise ValueError("No pad process change")
        return edit

    def candidate(self):
        """Return a detached, unfilled design for offline checks."""
        project = self._footprint._library.project
        pcb = project.board().pcb
        board = Design(project.streams[pcb.atoms[0].path].documents())
        if _library(board, self._refs) is not board.docs[self._footprint.uuid]:
            raise ValueError("Shared definition does not match the selected footprint")
        edit_pad(
            board,
            self._refs,
            self._number,
            local_id=self._local_id,
            **dict(self._options),
        )
        return board

    def preview(self):
        fp = self._footprint
        board = self.candidate()
        local, after = _target(board.docs[fp.uuid], self._number, self._local_id)
        before = next(a.body for a in fp._doc.of("PAD") if a.key[2] == local)
        return {
            "baseline": fp.source.digest,
            "uuid": fp.uuid,
            "revision": fp.revision,
            "local_id": local,
            "changed": list(self._refs),
            "users": [
                {
                    "kind": u.kind,
                    "document": u.source.document_uuid,
                    "owner": u.source.record_id,
                    "instance": u.source.instance_path,
                    "ref": u.designator,
                    "binding": u.binding,
                }
                for u in fp.users
            ],
            "before": deepcopy(before),
            "after": after,
            "needs_repour": board.needs_repour,
        }

    def write_copy(self, destination, *, client):
        from .candidate import save_candidate

        fp = self._footprint
        project = fp._library.project
        return save_candidate(
            client,
            project.manifest,
            Path(destination),
            self.candidate(),
            footprint_refs=self._refs,
            expected_digest=fp.source.digest,
        )


def edit_pad(
    board: Design,
    refs,
    number,
    *,
    local_id=None,
    size=None,
    mask=None,
    paste=None,
    connection=None,
    spokes=None,
):
    """Edit one shared pad in mm. An unnumbered NPTH requires its local ID.

    Pass spokes=(gap, width, None) to preserve the saved angle or inheritance.
    """
    lib = _library(board, refs)
    _, pad = _target(lib, number, local_id)
    hole = pad.get("hole") or {}
    drilled = bool(hole.get("width") or hole.get("height"))
    if not number and (
        pad.get("plated") is not False
        or not drilled
        or mask is None
        or any(v is not None for v in (size, paste, connection, spokes))
    ):
        raise ValueError("Only a mask change is supported on an unnumbered NPTH")
    if (
        pad["locked"]
        or pad["specialPad"]
        or (pad.get("defaultPad") or {}).get("padType")
        not in {"ELLIPSE", "OVAL", "RECT", "ROUND", "POLYGON"}
        or (drilled and hole.get("holeType") not in {"ROUND", "SLOT"})
    ):
        raise ValueError("Unsupported or locked pad")
    update = {}
    if size is not None:
        x, y = size
        finite(x, y)
        spec = dict(pad["defaultPad"], width=x / MIL, height=y / MIL)
        if spec["padType"] not in ("RECT", "OVAL", "ELLIPSE") or x <= 0 or y <= 0:
            raise ValueError("Invalid pad size or unsupported shape")
        shape(spec)
        update["defaultPad"] = spec
    for key, value in [("Solder", mask), ("Paste", paste)]:
        if value is not None:
            finite(value)
            for side in ("top", "bottom"):
                update[side + key + "Expansion"] = value / MIL
    if connection is not None:
        if connection not in ("DIRECT", "DIVERGENCE", "NON_CONNECT"):
            raise ValueError("Unknown connection")
        update["connectMode"] = connection
    if spokes is not None:
        space, width, angle = spokes
        finite(space, width)
        if connection != "DIVERGENCE" or min(space, width) <= 0:
            raise ValueError("Invalid thermal relief")
        update.update(spokeSpace=space / MIL, spokeWidth=width / MIL)
        if angle is not None:
            finite(angle)
            update["spokeAngle"] = angle % 360
    pad.update(update)
    board._invalidate_fills()


def paste_contours(board: Design, refs, *, solid=(), remove=()):
    """Convert selected zero-width paste outlines to solid windows, or remove duplicates.

    Automatic pad openings are independent. Inspect the exported film separately.
    """
    lib = _library(board, refs)
    solid, remove = set(solid), set(remove)
    ids = solid | remove
    chosen = [(h, r) for h, r in lib if h.get("id") in ids]
    if solid & remove or not ids or len(chosen) != len(ids):
        raise ValueError("Ambiguous contour IDs")
    for h, r in chosen:
        if (
            h["type"] != "POLY"
            or r["layerId"] not in (7, 8)
            or r["locked"]
            or r["width"]
            or r["polyType"] != "NORMAL"
        ):
            raise ValueError("Expected unlocked zero-width paste contours")
        pts = path_points(r["path"])
        if pts[0] != pts[-1] or not Polygon(pts).is_valid:
            raise ValueError("Invalid paste contour")
    for h, r in chosen:
        if h["id"] in remove:
            lib.remove((h, r))
        else:
            h["type"] = "FILL"
            del r["polyType"]
            r.update(
                path=[r["path"]],
                fillStyle="SOLID",
                isBridgingCopper=False,
                networkList=[],
                refs=[],
            )


def process_value(board: Design, kind, primitive_id, path, *, expected, value):
    """Replace one existing numeric or enum rule/stackup leaf, in Pro native units."""
    if (
        kind not in ("RULE", "LAYER_PHYS")
        or not path
        or kind == "RULE"
        and path[0] != "ruleContext"
    ):
        raise ValueError("Expected a rule context or physical layer")
    (record,) = [r for h, r in records(board.doc, kind) if h["id"] == primitive_id]
    if record.get("locked"):
        raise ValueError("Locked record")
    parent = record
    for k in path[:-1]:
        parent = parent[k]
    old = parent[path[-1]]
    if old != expected or type(expected) != type(old):
        raise ValueError("Stale process record")
    if type(old) in (int, float) and type(value) in (int, float):
        finite(value)
    elif not (isinstance(old, str) and isinstance(value, str) and value):
        raise ValueError("Invalid process value")
    parent[path[-1]] = value
    board._invalidate_fills()


def silk_path(board: Design, primitive_id, points, *, width, refs=None):
    """Reshape an existing open/closed silk stroke. Library points are footprint-local."""
    doc = board.doc if refs is None else _library(board, refs)
    (poly,) = [r for h, r in records(doc, "POLY") if h["id"] == primitive_id]
    points = list(points)
    finite(width)
    if poly["layerId"] not in (3, 4) or poly["locked"] or width <= 0 or len(points) < 2:
        raise ValueError("Invalid silk edit")
    path = []
    for x, y in points:
        finite(x, y)
        path.extend((x / MIL, -y / MIL))
    poly.update(width=width / MIL, path=path[:2] + ["L"] + path[2:])
    if refs is None:
        board.authorized.add(("POLY", primitive_id))
