"""Read-only projections of Pro PCB records. Coordinates are millimetres."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import groupby
from math import isfinite

from .easyeda_design import SourceLocation
from .stackup import MIL


@dataclass(frozen=True)
class BoardProperty:
    key: str
    value: str
    source: SourceLocation


@dataclass(frozen=True)
class Group:
    uuid: str
    name: str
    members: tuple[str, ...]
    source: SourceLocation


@dataclass(frozen=True)
class NetChain:
    uuid: str
    name: str
    members: tuple[str, ...]
    terminal_pads: tuple[str, str]
    source: SourceLocation


@dataclass(frozen=True)
class Dimension:
    uuid: str
    dimension_type: str
    layer: str
    points: tuple[tuple[float, float], ...]
    radius: float | None
    source: SourceLocation


@dataclass(frozen=True)
class Image:
    uuid: str
    layer: str
    at_x: float
    at_y: float
    width: float
    height: float
    rotate: float
    mirror: bool | None
    locked: bool | None
    source: SourceLocation


@dataclass(frozen=True)
class EmbeddedFile:
    uuid: str
    name: str
    media_type: str
    content: str
    source: SourceLocation


def _number(value):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError(f"Expected a finite PCB number, got {value!r}")
    return value


def grid_origin(body):
    try:
        return _number(body.get("originX")) * MIL, -_number(body.get("originY")) * MIL
    except OverflowError as exc:
        raise ValueError("Invalid PCB grid origin") from exc


def pad_clearance(context, film):
    if context is None:
        raise ValueError(f"Missing default {film} rule")
    top = _number(context.get("padTopExpan"))
    bottom = _number(context.get("padBotExpan"))
    if top != bottom:
        raise ValueError(f"Different front and back {film} expansions")
    if top < 0:
        raise ValueError(f"Negative default {film} expansion")
    return top * MIL


def properties(pcb):
    from .board_edit import custom_properties

    if pcb.design._pcb_property_scope == "native":
        yield from _native_properties(pcb)
    yield from custom_properties(pcb)


def _native_properties(pcb):
    rows = pcb._index["META"]
    if len(rows) > 1:
        raise ValueError("Ambiguous PCB metadata")
    for row in rows:
        for index, key in enumerate(("title", "description")):
            if key in row.body:
                value = row.body[key]
                if not isinstance(value, str):
                    raise ValueError(f"Invalid PCB {key}")
                yield BoardProperty(
                    key, value, replace(pcb._source(row), part_index=index)
                )


_GROUPABLE = frozenset(
    [
        "VIA",
        "PAD",
        "LINE",
        "ARC",
        "OBJ",
        "POLY",
        "FILL",
        "REGION",
        "POUR",
        "IMAGE",
        "TEARDROP",
        "FPC_FILL",
        "SHELL",
        "CREASE",
        "SHELLCUT",
        "SHELL_ENTITY",
        "BOSS",
        "STRING",
        "DIMENSION",
        "COMPONENT",
        "ATTR",
    ]
)


def groups(pcb):
    rows = pcb._index["GROUP"]
    members = defaultdict(list)
    for item in pcb._document.atoms:
        kind = item.key[1]
        if kind == "LAYER_FILL":
            if any(
                f.get("groupId") not in (None, "", 0, "0") for f in item.body["fill"]
            ):
                raise ValueError("Grouped LAYER_FILL children have no independent ID")
            continue
        if kind not in _GROUPABLE:
            continue
        group = item.body.get("groupId")
        if kind == "ATTR" and "groupID" in item.body:
            if "groupId" in item.body and item.body["groupID"] != group:
                raise ValueError("Conflicting attribute group IDs")
            group = item.body["groupID"]
        if group in (None, "", 0, "0"):
            continue
        if not isinstance(group, str) or not item.key[2]:
            raise ValueError(f"Invalid group member at {item.location()}")
        members[group].append(item.key[2])
    if members.keys() - {r.key[2] for r in rows}:
        raise ValueError("Missing PCB group")
    for row in rows:
        name = row.body.get("groupName")
        if not isinstance(name, str) or not row.key[2]:
            raise ValueError("Invalid group name")
        yield Group(row.key[2], name, tuple(members[row.key[2]]), pcb._source(row))


def net_chains(pcb):
    for row in pcb._index["X_NET"]:
        try:
            route = row.body["xNet"]
            pads = tuple(route[k]["padId"] for k in ("start", "end"))
            nodes = route["nodes"]
            if len(nodes) < 2 or any(
                node[field] != route[end][field]
                for node, end in ((nodes[0], "start"), (nodes[-1], "end"))
                for field in ("padId", "net")
            ):
                raise ValueError(f"Mismatched X_NET endpoints at {row.location()}")
            nets = tuple(k for k, _ in groupby(n["net"] for n in nodes))
            name = row.body["name"]
        except (KeyError, TypeError) as exc:
            raise ValueError(f"Invalid X_NET at {row.location()}") from exc
        if not all(isinstance(x, str) and x for x in (row.key[2], name, *pads, *nets)):
            raise ValueError(f"Incomplete X_NET at {row.location()}")
        yield NetChain(row.key[2], name, nets, pads, pcb._source(row))


def dimensions(pcb):
    for row in pcb._index["DIMENSION"]:
        b = row.body
        kind = b.get("type")
        coords = b.get("coords")
        if (
            not row.key[2]
            or not isinstance(kind, str)
            or not isinstance(coords, list)
            or len(coords)
            != {
                "LENGTH": 8,
                "RADIUS": 5,
                "ANGLE": 6,
            }.get(kind)
        ):
            raise ValueError(f"Invalid dimension at {row.location()}")
        values = [_number(c) * MIL for c in coords]
        radius = values.pop() if kind == "RADIUS" else None
        points = tuple((x, -y) for x, y in zip(values[::2], values[1::2]))
        yield Dimension(
            row.key[2],
            kind,
            pcb.layer_name(b.get("layerId")),
            points,
            radius,
            pcb._source(row),
        )


def images(pcb):
    for row in pcb._index["IMAGE"]:
        b = row.body
        x, y, w, h = (
            _number(b.get(k)) * MIL for k in ("startX", "startY", "width", "height")
        )
        if (
            not row.key[2]
            or w <= 0
            or h <= 0
            or any(
                key in b and type(b[key]) is not bool for key in ("mirror", "locked")
            )
        ):
            raise ValueError(f"Invalid image at {row.location()}")
        yield Image(
            row.key[2],
            pcb.layer_name(b.get("layerId")),
            x,
            -y,
            w,
            h,
            _number(b.get("angle")),
            b.get("mirror"),
            b.get("locked"),
            pcb._source(row),
        )


def embedded_files(pcb):
    yield from document_attachments(pcb._index["OBJ"], pcb.project.source, pcb._source)


def document_attachments(rows, project, source):
    """Resolve only OBJ rows owned by one board or library definition."""
    if not rows:
        return
    blobs = defaultdict(list)
    for docs in project.documents.values():
        if docs[0].kind == "BLOB":
            for item in docs[0].of("BLOB"):
                blobs[item.key[2]].append(item.body.get("content"))
    for row in rows:
        name = row.body.get("fileName")
        data = row.body.get("path")
        if (
            not row.key[2]
            or not isinstance(name, str)
            or not isinstance(data, str)
            or not data
        ):
            raise ValueError(f"Invalid PCB attachment at {row.location()}")
        if data.startswith("blob:"):
            key = data[5:]
            links = blobs[key]
            if (
                len(links) != 1
                or not isinstance(links[0], str)
                or sha256(links[0].encode()).hexdigest() != key
            ):
                raise ValueError(f"Missing or mismatched PCB blob {key}")
            data = links[0]
        if not data.startswith("data:") or "," not in data:
            raise ValueError(f"Invalid PCB data URL at {row.location()}")
        media = data[5:].partition(",")[0].partition(";")[0].lower()
        yield EmbeddedFile(row.key[2], name, media, data, source(row))


PROJECTIONS = {
    "properties": properties,
    "groups": groups,
    "net_chains": net_chains,
    "images": images,
    "dimensions": dimensions,
    "embedded_files": embedded_files,
}
