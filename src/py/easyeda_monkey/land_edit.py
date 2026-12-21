"""Apply an explicit set of shared pad dimensions and thermal reliefs to a Design."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from .candidate import changes
from .design import MIL, Design
from .easyeda_library import EasyEDALibrary
from .eprj3 import Project, compact
from .fabrication import _library, _target, edit_pad


@dataclass(frozen=True)
class LandEdit:
    """All placements of one footprint, one numbered pad. Dimensions are in mm."""

    refs: tuple[str, ...]
    number: str
    size: tuple[float, float] | None = None
    thermal: tuple[float, float] | None = None


def _validate(edit: LandEdit) -> None:
    if (
        not isinstance(edit.refs, tuple)
        or not all(isinstance(ref, str) and ref for ref in edit.refs)
        or len(set(edit.refs)) != len(edit.refs)
        or not isinstance(edit.number, str)
        or not edit.number
        or (edit.size is None and edit.thermal is None)
    ):
        raise ValueError("Expected explicit references, a pad number and a change")
    for pair in (edit.size, edit.thermal):
        if pair is not None and (
            not isinstance(pair, tuple)
            or len(pair) != 2
            or not all(
                type(v) in (float, int) and v > 0 and math.isfinite(v / MIL)
                for v in pair
            )
        ):
            raise ValueError("Expected two positive finite dimensions in mm")


def edit_lands(
    project: Project,
    board: Design,
    edits: Iterable[LandEdit],
    *,
    expected_digest: str,
) -> Design:
    """Fork a candidate and edit only explicitly selected native pads.

    A thermal pair specifies gap and spoke width, retaining the saved angle.
    Pass the entire batch in one call. An exact replay preserves poured data.
    Publish separately with candidate.save_candidate and its footprint allowlist.
    """
    if project.digest != expected_digest:
        raise ValueError("Stale project digest")
    saved = Project.read(project.manifest)
    if saved.digest != expected_digest or saved.duplicates:
        raise ValueError("Changed project or duplicate source record")
    pcb = saved.board().pcb
    desired = Design._from_stream(saved.streams[pcb.atoms[0].path])
    candidate = board.fork()
    changes(desired, candidate)
    library = EasyEDALibrary(saved)
    originals = {}
    seen = set()
    for edit in edits:
        _validate(edit)
        doc = _library(desired, edit.refs)
        uid = doc[0][1]["uuid"]
        if uid not in originals:
            fp = library.footprint(uid)
            if fp is None or any(u.designator not in edit.refs for u in fp.users):
                raise ValueError(f"Unapproved footprint user for {uid}")
            if any(c.path.suffix not in (".epcb2", ".esch2") for c in fp.copies):
                raise ValueError(f"Unsupported footprint embedding for {uid}")
            if _library(candidate, edit.refs) is not candidate.docs.get(uid):
                raise ValueError(f"Unexpected footprint binding for {uid}")
            originals[uid] = compact(doc)
        local, pad = _target(doc, edit.number, None)
        if (uid, local) in seen:
            raise ValueError(f"Repeated pad request for {uid}/{local}")
        seen.add((uid, local))
        if any(desired.parts[ref][1]["locked"] for ref in edit.refs):
            raise ValueError("Locked component")
        if (
            edit.thermal
            and not {"connectMode", "spokeSpace", "spokeWidth"} <= pad.keys()
        ):
            raise ValueError("Missing native thermal controls")
        original = pad.copy()
        edit_pad(
            desired,
            edit.refs,
            edit.number,
            size=edit.size,
            connection="DIVERGENCE" if edit.thermal else None,
            spokes=(*edit.thermal, None) if edit.thermal else None,
        )
        if pad == original:
            # Keep integer encodings when conversion to mil produced equal floats.
            pad.update(original)
        if edit.size:
            physical = desired.pad(edit.refs[0], edit.number)
            if not physical.hole.is_empty and (
                not physical.plated
                or not physical.copper.contains_properly(physical.hole)
            ):
                raise ValueError("Resized copper must surround the plated drill")
    if not seen:
        raise ValueError("Empty pad batch")
    for uid, original in originals.items():
        current = compact(candidate.docs[uid])
        if current == compact(desired.docs[uid]):
            continue
        if current != original:
            raise ValueError(f"Unexpected candidate footprint change for {uid}")
        candidate.docs[uid][:] = desired.docs[uid]
        candidate._invalidate_fills()
    return candidate
