"""Build a fresh closed folder project from a recipe. No session or routing policy here."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from random import Random
from typing import TYPE_CHECKING, TypeVar

from .design import Design, records
from .eprj3 import Project, Stream, compact, decode
from .native import (
    _require_edit_client,
    _validate_members,
    project_digest,
    validate_sources,
)
from .transaction import _replace_fields, patch, publish_copy

if TYPE_CHECKING:
    from .easyeda_design import EasyEDADesign
    from .easyeda_pcb import EasyEDAPcb


_T = TypeVar("_T")


@dataclass(frozen=True)
class Selection:
    """The caller owns the winning design. Scores are in input order."""

    design: EasyEDADesign
    index: int
    score: float
    scores: tuple[float | None, ...]
    seed: int


def select_candidate(
    source: EasyEDADesign,
    proposals: Iterable[_T],
    evaluate: Callable[[EasyEDADesign, _T, Random], float | None],
    *,
    seed: int,
) -> Selection:
    """Evaluate ordered proposals on fresh forks, minimizing finite scores.

    The callback edits only its fork. Return None for a known violation.
    Equal scores favor the first proposal. Exceptions abort the search.
    """
    if type(seed) is not int:
        raise ValueError("Expected an integer seed")
    rng = Random(seed)
    scores = []
    winner = None
    best = None
    try:
        for i, proposal in enumerate(proposals):
            branch = source.fork()
            try:
                score = evaluate(branch, proposal, rng)
                if score is not None:
                    if type(score) not in (int, float) or not isfinite(score):
                        raise ValueError("Expected a finite candidate score or None")
                    if best is None or score < best:
                        if winner is not None:
                            winner.close()
                        winner, index, best = branch, i, score
                scores.append(score)
            finally:
                if branch is not winner:
                    branch.close()
        if winner is None:
            raise ValueError("No feasible candidate")
        winner.assert_current()
        return Selection(winner, index, best, tuple(scores), seed)
    except BaseException:
        if winner is not None:
            winner.close()
        raise


def _saved_target(pcb):
    design = pcb.design
    design.assert_current()
    if design.pcb is not pcb or design.updates():
        raise ValueError("Use the saved PCB without pending changes")
    board = design.project.source.board(design.board_uuid)
    return design.project_path, {"board": board.title, "pcb": pcb.uuid}


def check_board_layout(
    pcb: EasyEDAPcb,
    client,
    session: str,
    *,
    baseline: dict,
    task: dict,
    reopen: bool = False,
    render_top=None,
) -> dict:
    """Compare the bound local session with a placement baseline."""
    from .layout import _local_path, _mapped_target, check_layout

    path, target = _saved_target(pcb)
    actual = _local_path(client._sessions().get(session, {}).get("path"))
    if actual.resolve() != path.resolve():
        raise ValueError("Session does not own the selected project")
    return check_layout(
        client,
        session,
        **_mapped_target(client, session, target),
        baseline=baseline,
        task=task,
        reopen=reopen,
        render_top=render_top,
    )


def route_board(
    pcb: EasyEDAPcb,
    client,
    *,
    net,
    out: str | Path,
    freerouting: str | Path | None = None,
    timeout: float = 120.0,
) -> dict:
    """Start an explicit external routing job from a closed, saved board."""
    from .routing import route_pcb

    path, target = _saved_target(pcb)
    return route_pcb(
        client,
        source=path,
        **target,
        net=net,
        out=out,
        freerouting=freerouting,
        timeout=timeout,
    )


def _indexed(design, kinds):
    return {(h["type"], h["id"]): r for h, r in design.doc if h["type"] in kinds}


def _identity(board, ref):
    owner, c, lib = board.parts[ref]
    attrs = {k: v["value"] for k, v in board.attrs[owner].items()}
    pads = {}
    for h, p in records(lib, "PAD"):
        uid = h["id"]
        if uid in pads:
            raise ValueError("Duplicate pad ID")
        pads[uid] = {
            k: p.get(k)
            for k in (
                "num",
                "centerX",
                "centerY",
                "layerId",
                "padAngle",
                "hole",
                "relativeAngle",
                "plated",
                "padOffsetX",
                "padOffsetY",
                "specialPad",
                "padType",
            )
        }
    return (
        owner,
        {k: v for k, v in c.items() if k not in ("x", "y", "angle", "layerId")},
        attrs,
        pads,
    )


def compare_saved(before: Design, after: Design) -> dict:
    """Compare saved PCB records, separating the host's revision metadata.

    Use changes for pre-save authorization. This comparison cannot establish
    project integrity, fill equivalence, or permission to publish a candidate.
    """
    current = Design(after.docs)
    first = before.doc[0][1]
    last = current.doc[0][1]
    revision = {}
    for key in ("client", "version", "updateTime"):
        if key in first and key in last and compact(first[key]) != compact(last[key]):
            revision[key] = (first[key], last[key])
            last[key] = first[key]
    return {"revision": revision, "changes": changes(before, current)}


def changes(before: Design, after: Design):
    """List source-level changes independently of a recipe's declared operations."""
    if (
        before.parts.keys() != after.parts.keys()
        or before.doc[0][1]["uuid"] != after.doc[0][1]["uuid"]
    ):
        raise ValueError("PCB or component set changed")
    if before.nets != after.nets:
        raise ValueError("Pad net assignments changed")
    result = {
        "networks": [],
        "moved": [],
        "footprints": [],
        "routing": [],
        "areas": [],
        "process": [],
        "silk": [],
    }
    for ref in sorted(before.parts):
        if compact(_identity(before, ref)) != compact(_identity(after, ref)):
            raise ValueError(f"Changed part identity, attributes or pad stack: {ref}")
        if any(
            compact(before.parts[ref][1].get(k)) != compact(after.parts[ref][1].get(k))
            for k in ("x", "y", "angle", "layerId")
        ):
            if before.parts[ref][1]["locked"]:
                raise ValueError(f"Locked {ref}")
            result["moved"].append(ref)
        if compact(before.parts[ref][2]) != compact(after.parts[ref][2]):
            result["footprints"].append(ref)
    groups = {
        "networks": ("NET", "EQLEN_GRP", "DIFF_PAIR", "NET_CLASS"),
        "routing": ("LINE", "VIA", "ARC"),
        "areas": ("POUR", "REGION"),
        "process": (
            "PREFERENCE",
            "PRIMITIVE",
            "RULE",
            "LAYER_PHYS",
            "RULE_SELECTOR",
            "LAYER",
        ),
        "silk": ("STRING", "ATTR", "POLY", "FILL"),
    }
    known = {kind for kinds in groups.values() for kind in kinds}
    for d in (before, after):
        if len({(h["type"], h.get("id")) for h, r in d.doc}) != len(d.doc):
            raise ValueError("Duplicate source record")

    def protected(d):
        return [
            (h, r) for h, r in d.doc if h["type"] not in known | {"COMPONENT", "POURED"}
        ]

    if compact(protected(before)) != compact(protected(after)):
        raise ValueError("Unapproved source record")
    for group, kinds in groups.items():
        a, b = (_indexed(d, kinds) for d in (before, after))
        for key in sorted(a.keys() | b.keys()):
            if compact(a.get(key)) == compact(b.get(key)):
                continue
            if a.get(key, {}).get("locked") or any(
                obj.get(key, {}).get("layerId") == 11 for obj in (a, b)
            ):
                raise ValueError(f"Locked primitive or board outline changed: {key}")
            if group == "silk" and any(
                obj[key].get("layerId") not in (3, 4) for obj in (a, b) if key in obj
            ):
                raise ValueError(f"Non-silk graphic changed: {key}")
            result[group].append(key)
    return result


def _check_via_regions(board, diff):
    # Pro 4.1 can discard VIA in live REGION rules and still report DRC 0.
    if not any(diff[key] for key in ("moved", "footprints", "areas", "routing")):
        return
    if not any(
        "VIA" in r.get("prohibitType", ()) or 3 in r.get("prohibitType", ())
        for doc in (board.doc, *(part[2] for part in board.parts.values()))
        for _, r in records(doc, "REGION")
    ):
        return
    hits = board.via_keepouts()
    if hits:
        raise ValueError(f"Via in prohibited region: {hits[0]}")


def save_candidate(
    client,
    manifest: Path,
    destination: Path,
    board: Design,
    *,
    movable=(),
    footprint_refs=(),
    process_ids=(),
    network_ids=(),
    primitive_ids=(),
    expected_digest=None,
    repour=False,
):
    """Write one new copy and validate its source. No modification of the input.

    Supply the starting digest for native manifests with a profile. Use primitive_ids
    for hand-edited routing, areas and silk. Design methods declare their own edits.
    Explicit consent is required for changed library users and rule/stackup records.
    Unchanged local library docs are left alone. Refuse inconsistent embedded copies.
    With repour=True the destination is a new verification directory. Return the
    manifest under project/ only after a native rebuild and independent reopen.
    """
    if type(repour) is not bool:
        raise TypeError("Expected a boolean repour option")
    if manifest.is_symlink() or manifest.parent.is_symlink():
        raise ValueError("Unsafe project path")
    source = manifest.resolve(strict=True)
    dest = destination.resolve()
    if (
        source.suffix != ".eprj3"
        or dest.is_relative_to(source.parent)
        or dest.exists()
        or destination.is_symlink()
    ):
        raise ValueError("Choose a new sibling directory for a local folder project")
    if any(f.is_symlink() for f in source.parent.rglob("*")):
        raise ValueError("Unexpected symlink in seed project")
    (pcb,) = (source.parent / "pcb").glob("*.epcb2")
    baseline = project_digest(source)
    if expected_digest is not None and expected_digest != baseline:
        raise ValueError("Stale project")
    text = source.read_bytes().decode()
    start = len(text) - len(text.lstrip("\ufeff \r\n\t"))
    obj = decode(text[start:])
    project = None
    if "profile" in obj:
        if expected_digest is None:
            raise ValueError("Supply the original project digest")
        project = Project.read(source)
        if project.digest != baseline or project.duplicates:
            raise ValueError("Stale project or duplicate source record")
        if (
            project.board().pcb.atoms[0].path
            != pcb.relative_to(source.parent).as_posix()
        ):
            raise ValueError("Unexpected PCB identity")
    pcb_stream = Stream.parse(pcb.read_bytes())
    seed = Design(pcb_stream.documents())
    # Reindex after low-level record edits so stale caches cannot hide net changes.
    allowed = board.authorized | set(primitive_ids)
    board = Design(board.docs)
    diff = changes(seed, board)
    if len(list(source.parent.glob("*.eprj3"))) != 1:
        raise ValueError("Expected one project manifest")
    for field, permitted in [
        ("moved", movable),
        ("footprints", footprint_refs),
        ("process", process_ids),
        ("networks", network_ids),
        ("silk", allowed),
        ("areas", allowed),
        ("routing", allowed),
    ]:
        extra = set(diff[field]) - set(permitted)
        if extra:
            raise ValueError(f"Unapproved {field} changes: {sorted(extra)}")
    _check_via_regions(board, diff)
    libs = {
        board.attrs[board.parts[name][0]]["Footprint"]["value"]
        for name in diff["footprints"]
    }
    if project is not None:
        for uid in libs:
            for document, owner, ref in project.users[uid]:
                if ref not in diff["footprints"] or (
                    document == project.board().pcb.uuid and owner != seed.parts[ref][0]
                ):
                    raise ValueError(
                        f"Unapproved footprint user: {uid}/{document}/{owner}"
                    )
    if board.docs.keys() != seed.docs.keys() or any(
        compact(doc) != compact(seed.docs[k])
        for k, doc in board.docs.items()
        if k not in libs and doc is not board.doc
    ):
        raise ValueError("Unexpected embedded library change")
    cached = records(board.doc, "POURED")
    if cached and compact(cached) != compact(records(seed.doc, "POURED")):
        raise ValueError("Modified fill cache")
    if repour:
        if project is None or not records(board.doc, "POUR"):
            raise ValueError(
                "Native repour requires a project profile and pour boundaries"
            )
        board.doc[:] = [(h, row) for h, row in board.doc if h["type"] != "POURED"]
    elif cached and any(
        diff[k]
        for k in ("moved", "routing", "areas", "process", "footprints", "networks")
    ):
        raise ValueError("Stale poured data")
    files = {pcb: patch(pcb_stream, board.docs)}
    if libs:
        for page in source.parent.rglob("*.esch2"):
            page_stream = Stream.parse(page.read_bytes())
            docs = page_stream.documents()
            shared = libs.intersection(docs)
            for key in shared:
                if compact(docs[key][1:]) != compact(seed.docs[key][1:]):
                    raise ValueError(
                        f"Conflicting embedded footprint {key} in {page.name}"
                    )
                docs[key] = docs[key][:1] + board.docs[key][1:]
            if shared:
                files[page] = patch(page_stream, docs)
    updates = {
        f.relative_to(source.parent).as_posix(): data for f, data in files.items()
    }
    updates[source.name] = _replace_fields(
        text, start, obj, dict(obj, name=dest.name)
    ).encode()

    def validate(path):
        if project is not None:
            result = Project.read(path)
            if result.board().pcb.uuid != project.board().pcb.uuid:
                raise ValueError("Unexpected PCB identity")
            if result.duplicates:
                raise ValueError("Duplicate source record")
            validate_sources(client, result)
        else:
            names = [f.relative_to(source.parent).as_posix() for f in files]
            _validate_members(client, path.parent, names)

    def write(folder):
        return publish_copy(
            source, folder, baseline, updates, validate, rename=dest.name + ".eprj3"
        )

    if not repour:
        return write(destination)
    from .native import _verify_refill_copy
    from .transaction import CopyReceipt

    selected = project.board()

    def prepare(folder):
        path = write(folder)
        return CopyReceipt(
            path,
            baseline,
            project_digest(path),
            selected.uuid,
            selected.pcb.uuid,
            "format-only-repour-required",
            (),
            (),
        )

    preview = {
        "baseline": baseline,
        "changes": diff,
        "invalidated_fills": [h["id"] for h, _ in records(seed.doc, "POURED")],
    }
    with client.task() as task:
        # Check capability before staging. Repour and reopen each verify
        # ownership and effective mode again on their own live session.
        task._local_open_options(allow_start=True)
        return _verify_refill_copy(
            task,
            destination,
            project,
            selected.uuid,
            selected.pcb.uuid,
            preview,
            prepare,
        ).path


class GeometryEdit:
    """Source-addressed footprint and copper changes on one selected PCB."""

    def __init__(self, pcb):
        self.pcb = pcb
        self.project = pcb.design.project.source
        self.model = pcb._geometry
        self.member = pcb._document.atoms[0].path
        self.stream = self.project.streams[self.member]
        self.fonts = getattr(self.model, "font_cache", {})

    def preview(self):
        from copy import deepcopy

        rows = {(a.key[1], a.key[2]): a for a in self.pcb._document.atoms}
        after = {(h["type"], h.get("id")): r for h, r in self.model.doc}
        actions = []
        for kind, uid in sorted(self.model.authorized):
            old = rows.get((kind, uid))
            new = after.get((kind, uid))
            expected = old.body if old else None
            if expected == new:
                continue
            address = (
                old.location()
                if old
                else {
                    "path": self.member,
                    "document": self.pcb.uuid,
                    "type": kind,
                    "id": uid,
                }
            )
            actions.append(
                {**address, "expected": deepcopy(expected), "value": deepcopy(new)}
            )
        for key, body in self.fonts.items():
            actions.append(
                {
                    "path": self.member,
                    "document": "FONT",
                    "type": "FONT",
                    "id": key,
                    "expected": None,
                    "value": deepcopy(body),
                }
            )
        warnings = (
            ["PRO_IGNORES_STRING_BOLD"]
            if any(
                a["type"] == "STRING" and a["value"] and a["value"].get("bold")
                for a in actions
            )
            else []
        )
        return {
            **({"warnings": warnings} if warnings else {}),
            "baseline": self.project.digest,
            "actions": actions,
            "status": "planned" if actions else "no_changes",
            "invalidated_fills": [a.key[2] for a in self.pcb._index["POURED"]]
            if self.model.needs_repour
            else [],
        }

    def updates(self):
        raw = patch(self.stream, self.model.docs)
        if self.fonts:
            stream = Stream.parse(raw)
            head = stream.active[self.pcb.uuid][0]
            ticket = max(a.header.get("ticket", 0) for a in stream.atoms) + 1
            meta = {
                k: head.body[k]
                for k in ("updateTime", "version", "editVersion")
                if k in head.body
            }
            records = [
                (
                    {"type": "DOCHEAD", "ticket": ticket},
                    dict(meta, docType="FONT", client="", uuid="FONT", user={}),
                )
            ]
            records.extend(
                ({"type": "FONT", "ticket": ticket + i, "id": key}, body)
                for i, (key, body) in enumerate(self.fonts.items(), 1)
            )
            data = "".join(
                compact(h) + "||" + compact(r) + "|\n" for h, r in records
            ).encode()
            stream.lines.insert(head.line - 1, data)
            raw = b"".join(stream.lines)
            if Stream.parse(raw).documents()["FONT"] != records:
                raise ValueError("Mismatched font cache")
        return {self.member: raw}

    def save_copy(self, destination, client, allowed, movable):
        """Publish only the geometry authorized by exact native kind and ID."""
        from .transaction import CopyReceipt

        diff = changes(Design(self.stream.documents()), self.model)
        scope = set(allowed)
        if any(("FONT", key) not in scope for key in self.fonts):
            raise PermissionError("Unauthorized FONT record")
        for group, ids in diff.items():
            denied = set(ids) - (set(movable) if group == "moved" else scope)
            if denied:
                raise PermissionError(f"Unauthorized {group} {sorted(denied)}")
        _check_via_regions(self.model, diff)
        if client is None:
            raise ValueError("Local client required")
        _require_edit_client(client)

        def validate(path):
            result = Project.read(path)
            if result.board(self.pcb.design.board_uuid).pcb.uuid != self.pcb.uuid:
                raise ValueError("Wrong staged PCB")
            validate_sources(client, result)

        path = publish_copy(
            self.project.manifest,
            destination,
            self.project.digest,
            self.updates(),
            validate,
        )
        return CopyReceipt(
            path,
            self.project.digest,
            Project.read(path).digest,
            self.pcb.design.board_uuid,
            self.pcb.uuid,
            "format-only-repour-required" if self.model.needs_repour else "format-only",
            (),
            (),
        )


def preflight_geometry(project: Project) -> dict:
    """Screen a saved candidate before repour, without consulting any POURED data.

    Audit the planned routes, pads and drilled walls against an empty set of
    zones. A disconnected net or an open end may need the future fill. Report
    these observations without certifying connectivity or clearance.
    """
    from shapely import Polygon
    from shapely.errors import GEOSException

    from .copper import CopperBoard
    from .design import path_points
    from .geometry import edge_conflicts, features
    from .stackup import Stackup

    if project.duplicates:
        raise ValueError("Duplicate project records")
    if project_digest(project.manifest) != project.digest:
        raise ValueError("Stale project")
    board = project.board()
    pcb = board.pcb
    try:
        design = Design._from_stream(project.streams[pcb.atoms[0].path])
        stack = Stackup.read(design.doc) if records(design.doc, "LAYER") else None
        plan = CopperBoard.plan_geometry(design)
        if plan.edge.is_empty or not plan.edge.is_valid:
            raise ValueError("Invalid board outline")
        pours = records(design.doc, "POUR")
        if not pours:
            raise ValueError("No pour definitions to repour")
        nets = design.net_names.copy()
        for header, _ in records(design.doc, "NET"):
            kind, name = decode(header["id"])
            if kind != "NET" or not isinstance(name, str):
                raise ValueError("Invalid net record")
            nets.add(name)
        for head, row in design.doc:
            kind = head["type"]
            if kind not in {"LINE", "ARC", "VIA", "POUR"}:
                continue
            if kind in {"LINE", "ARC"} and row["layerId"] not in design.layers:
                continue
            uid = head["id"]
            if (
                not isinstance(row.get("netName"), str)
                or not row["netName"]
                or row["netName"] not in nets
            ):
                raise ValueError(f"Missing or unknown net at {kind} {uid}")
            if kind == "ARC" and row.get("arcType") != "DOT":
                raise ValueError(f"Unsupported arc {uid}")
        for header, row in pours:
            spec = row["pourType"]
            if (
                spec["pourType"] != "SOLID"
                or type(spec["fineness"]) not in (float, int)
                or spec["fineness"] <= 0
                or not row["path"]
            ):
                raise ValueError(f"Invalid or unsupported pour {header['id']}")
            boundary = Polygon()
            for path in row["path"]:
                points = path_points(path)
                ring = Polygon(points)
                if ring.is_empty or not ring.is_valid or points[0] != points[-1]:
                    raise ValueError(f"Invalid pour boundary {header['id']}")
                boundary = boundary.symmetric_difference(ring)
            if not boundary.intersection(plan.edge).area:
                raise ValueError(f"No pour area inside board for {header['id']}")

        empty = CopperBoard(plan.pads, plan.traces, plan.vias, [], plan.edge, stack)
        # Conductors are clipped to the board during audit. Check the full
        # envelopes first so clipping cannot hide a route across a cutout.
        routes = (f for f in features(empty) if f.kind in {"track", "via"})
        if hits := edge_conflicts(routes, plan.edge):
            first = hits[0]
            raise ValueError(f"Route outside board at {first['name']} ({first['net']})")
        audit = empty.audit()
        if audit["shorts"]:
            raise ValueError(f"Pre-pour short between {audit['shorts']}")
    except (KeyError, IndexError, TypeError, AttributeError, GEOSException) as error:
        raise ValueError(
            f"Malformed candidate geometry on {pcb.uuid}: {error}"
        ) from error
    return {
        "evidence": plan.evidence,
        "project_sha256": project.digest,
        "board": board.uuid,
        "pcb": pcb.uuid,
        "layers": list(design.layers),
        "pads": len(plan.pads),
        "trace_segments": len(plan.traces),
        "vias": len(plan.vias),
        "pours": len(pours),
        "disconnected_nets": sorted(audit["disconnected"]),
        "open_ends": len(audit["open_ends"]),
        "shorts": [],
    }
