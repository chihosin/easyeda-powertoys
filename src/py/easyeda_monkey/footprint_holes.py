"""Resolve real non-pad slots from embedded EasyEDA 3.0 footprint documents."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .layout import _number, _plain_ring, _rotation, _straight_path


@dataclass(frozen=True)
class Slot:
    """A non-plated native opening in board-space mil."""

    id: str
    source: str
    center: tuple[float, float] | None
    radius: float | None
    ring: tuple[tuple[float, float], ...] = ()


def _records(source: str):
    """Yield actual 3.0 record pairs, including their native document heads."""
    for line in source.split("\n"):
        if line.strip():
            raw_header, body = line.rstrip().split("||", 1)
            header = json.loads(raw_header)
            body = body.removesuffix("|")
            if not body and header["type"] in {"NET", "RULE_SELECTOR"}:
                continue
            yield header, json.loads(body)


def _read_footprint(row: dict) -> dict:
    uuid = row["footprintUuid"]
    records = iter(_records(row["documentSource"]))
    head, body = next(records)
    if (
        head["type"] != "DOCHEAD"
        or body["docType"] != "FOOTPRINT"
        or body["uuid"] != uuid
    ):
        raise ValueError("The footprint source identifies a different document.")
    parsed = {}
    for header, value in records:
        if header["type"] == "DOCHEAD":
            # The editor can prefix its original footprint with a fresh header
            # and META. Both headers describe the same version of one document.
            if any(
                value.get(key) != body.get(key)
                for key in ("docType", "uuid", "version")
            ):
                raise ValueError(
                    "A later footprint header identifies a different document version."
                )
            continue
        identity = (header["type"], header["id"])
        if identity in parsed:
            raise ValueError("Duplicate footprint source record.")
        parsed[identity] = value
    if not parsed:
        raise ValueError("Missing footprint records.")
    return parsed


def footprint_content(section: dict) -> dict:
    """Compare stored footprint records without source-header runtime metadata."""
    if section.get("status") != "read":
        return section
    rows = []
    for row in section["data"]:
        try:
            records = _read_footprint(row)
            content = [
                [kind, item, value] for (kind, item), value in sorted(records.items())
            ]
            rows.append({"footprintUuid": row["footprintUuid"], "records": content})
        except (ValueError, KeyError, TypeError, AttributeError, StopIteration):
            rows.append(row)
    return {
        "status": "read",
        "data": sorted(rows, key=lambda row: json.dumps(row, sort_keys=True)),
    }


def _point(component: dict | None, x: float, y: float) -> tuple[float, float]:
    if component is None:
        return x, y
    if component["side"] == "bottom":
        x = -x
    dx, dy = _rotation(x, y, component["rotation"])
    return component["x"] + dx, component["y"] + dy


def _path(item: str, source: str, path: Any, component: dict | None) -> Slot | None:
    if not isinstance(path, list) or len(path) < 4:
        return None
    if path[0] == "CIRCLE":
        if len(path) == 4 and all(map(_number, path[1:])) and path[3] > 0:
            return Slot(item, source, _point(component, path[1], path[2]), path[3])
        return None
    points = [list(point) for point in _straight_path(path)]
    if not _plain_ring(points):
        return None
    return Slot(item, source, None, None, tuple(_point(component, *p) for p in points))


def slots(
    item: str, row: dict, component: dict | None = None
) -> tuple[list[Slot], list[str]]:
    """Decode independently filled native circular or straight polygons."""
    raw = row.get("path")
    if row.get("fillStyle") != "SOLID" or not isinstance(raw, list) or not raw:
        return [], [item]
    found = []
    unknown = []
    for index, path in enumerate(raw):
        identity = f"{item}.{index}"
        opening = _path(identity, item, path, component)
        if opening is None:
            unknown.append(identity)
        else:
            found.append(opening)
    return found, unknown


def _local_pads(component: dict, records: dict, pads: list) -> dict | None:
    placed = {row["id"]: row for row in pads if row["component_id"] == component["id"]}
    local = {
        component["id"] + item: value
        for (kind, item), value in records.items()
        if kind == "PAD"
    }
    if not local or placed.keys() != local.keys():
        return None
    for item, physical in placed.items():
        expected = local[item]
        if physical["number"] != expected.get("num"):
            return None
        center = (expected.get("centerX"), expected.get("centerY"))
        actual = (physical.get("x"), physical.get("y"))
        if not all(map(_number, (*center, *actual))):
            return None
        # Flattened native pads have a 0.1 mil coordinate resolution.
        if math.dist(_point(component, *center), actual) > 0.15:
            return None
    return local


def footprint_openings(
    sources: list, components: list, pads: list
) -> tuple[list[Slot], list[str], list[str], dict]:
    """Return mapped pad definitions, openings and the scope that cannot be verified."""
    by_uuid: dict[str, dict | None] = {}
    for row in sources:
        if not isinstance(row, dict) or not isinstance(row.get("footprintUuid"), str):
            continue
        uuid = row["footprintUuid"]
        try:
            by_uuid[uuid] = None if uuid in by_uuid else _read_footprint(row)
        except (ValueError, KeyError, TypeError, AttributeError, StopIteration):
            by_uuid[uuid] = None

    found, unknown, unverified = [], [], []
    pad_sources = {}
    for component in components:
        footprint = component.get("footprint") or {}
        records = by_uuid.get(footprint.get("uuid"))
        if (
            records is None
            or component.get("side") not in ("top", "bottom")
            or not all(_number(component.get(key)) for key in ("x", "y", "rotation"))
        ):
            unverified.append(component["designator"])
            continue
        canvas = records.get(("CANVAS", "CANVAS"), {})
        origin = canvas.get("originX", 0), canvas.get("originY", 0)
        if not all(map(_number, origin)):
            unverified.append(component["designator"])
            continue
        placed_origin = _point(component, -origin[0], -origin[1])
        transform = component | {"x": placed_origin[0], "y": placed_origin[1]}
        local = _local_pads(transform, records, pads)
        if local is None:
            unverified.append(component["designator"])
            continue
        pad_sources.update(local)
        for (kind, item), row in records.items():
            layer = row.get("layerId")
            if layer == 12 and kind == "FILL":
                filled, missing = slots(f"{component['id']}/{item}", row, transform)
                found.extend(filled)
                unknown.extend(missing)
            elif kind not in {"LAYER", "LAYER_PHYS"} and (
                (layer == 12 and kind != "PAD") or layer == 47
            ):
                unknown.append(f"{component['id']}/{item}")
    return found, unknown, unverified, pad_sources


def footprint_slots(
    sources: list, components: list, pads: list
) -> tuple[list[Slot], list[str], list[str]]:
    """Report non-pad footprint openings and any unsupported source."""
    found, unknown, unverified, _ = footprint_openings(sources, components, pads)
    return found, unknown, unverified


def document_footprints(source: str, pcb: str) -> list[dict]:
    """Extract embedded footprint documents from a stream with the selected PCB."""
    records: list[tuple[dict, dict]] = []
    footprints = []
    pcb_count = 0

    def consume() -> None:
        nonlocal pcb_count
        if not records:
            return
        header = records[0][1]
        kind = header["docType"]
        if kind == "PCB":
            if header["uuid"] != pcb:
                raise ValueError("The source stream identifies a different PCB.")
            pcb_count += 1
        if kind == "FOOTPRINT":
            canonical = "".join(
                f"{json.dumps(raw_header)}||{json.dumps(body)}|\n"
                for raw_header, body in records
            )
            footprints.append(
                {"footprintUuid": header["uuid"], "documentSource": canonical}
            )

    for header, body in _records(source):
        if header["type"] == "DOCHEAD":
            consume()
            records = []
        elif not records:
            raise ValueError("The source stream is missing a document head.")
        records.append((header, body))
    consume()
    if pcb_count != 1:
        raise ValueError("Expected one matching PCB document in its source stream.")
    return footprints


def _board_evidence(source: str, pcb: str) -> tuple[str, dict]:
    version = None
    selected = False
    records = {}
    kinds = {"COMPONENT", "PAD", "PAD_NET", "FILL", "VIA"}
    for header, body in _records(source):
        kind = header["type"]
        if kind == "DOCHEAD":
            selected = body["docType"] == "PCB" and body["uuid"] == pcb
            if selected:
                if version is not None:
                    raise ValueError("Duplicate PCB source document.")
                version = body["version"]
        elif selected and kind in kinds:
            key = kind, header["id"]
            if key in records:
                raise ValueError("Duplicate PCB source record.")
            records[key] = body
    if not isinstance(version, str) or not version:
        raise ValueError("Missing the selected PCB's source version.")
    return version, records


def saved_footprints(path: object, live_source: str, pcb: str) -> list[dict]:
    """Read a matching folder project's embedded copies when native export omits them."""
    if not isinstance(path, str) or not path:
        return []
    manifest = Path(path)
    if manifest.suffix.lower() != ".eprj3" or not manifest.is_file():
        return []
    try:
        index = json.loads(manifest.read_text(encoding="utf-8"))
        row = index["profile"]["pcbs"][pcb]
        title = row["title"]
        if (
            row["uuid"] != pcb
            or not isinstance(title, str)
            or Path(title).name != title
        ):
            return []
        source_dir = manifest.parent / "pcb"
        file = source_dir / f"{title}.epcb2"
        if file.is_symlink() or source_dir.is_symlink():
            return []
        saved_source = file.read_text(encoding="utf-8")
        if _board_evidence(saved_source, pcb) != _board_evidence(live_source, pcb):
            return []
        return document_footprints(saved_source, pcb)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
