"""Assemble new folder projects in private snapshots, without touching a user tree."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from time import time_ns
from uuid import uuid4

from .eprj3 import compact


class Draft:
    """Lifetime shared by forks. Adding a member always creates a fresh snapshot."""

    def __init__(self, destination):
        self.destination = destination
        self._directory = tempfile.TemporaryDirectory(prefix="easyeda-project-")
        self.root = Path(self._directory.name).resolve()

    def __deepcopy__(self, memo):
        return self


def manifest_bytes(data):
    """Match the desktop client's folder manifest formatting on first open."""
    return json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False).encode()


def _id():
    return uuid4().hex[:16]


def _name(value):
    if (
        not isinstance(value, str)
        or not value
        or value in (".", "..")
        or any(ch in value for ch in "/\\:\x00\r\n")
    ):
        raise ValueError(f"Invalid project or sheet name {value!r}")
    return value


def create(cls, name, directory, project_path):
    filename = _name(name) + ".eprj3"
    if project_path is not None:
        path = Path(project_path)
        if path.suffix != ".eprj3" or (
            directory is not None and path.parent != Path(directory)
        ):
            raise ValueError("Expected an .eprj3 manifest inside the project directory")
        directory, filename = path.parent, _name(path.name)
    draft = Draft(directory)
    board = _id()
    manifest = draft.root / filename
    profile = {
        "boards": {board: {"uuid": board, "title": "Board1", "zIndex": 1}},
        "schematics": {},
        "sheets": {},
        "pcbs": {},
        "panels": {},
        "blockSymbols": {},
    }
    manifest.write_bytes(
        manifest_bytes({"name": name, "format": "folder", "profile": profile})
    )
    project = cls.from_file(manifest)
    object.__setattr__(project, "_draft", draft)
    return project


def _record(kind, key, body):
    header = {"type": kind, "ticket": 1}
    if key is not None:
        header["id"] = key
    return compact(header) + "||" + compact(body) + "|\n"


def _document(kind, uid, meta, stamp):
    head = {
        "docType": kind,
        "uuid": uid,
        "client": _id(),
        "updateTime": stamp,
        "version": str(stamp),
        "user": {},
    }
    return _record("DOCHEAD", None, head) + _record("META", "META", meta)


def _prepare(project):
    if project._draft is None:
        raise ValueError("Adding native documents requires a new project")
    design = project._design()
    design.assert_current()
    if design._has_document_edits():
        raise ValueError("Finish assembling the project before editing its documents")
    return design, project.to_json(), time_ns() // 1_000_000


def _extend(design, data, additions, *, removed=None, restored=None):
    """Validate a new generation before switching the builder and its root handles."""
    project = design.project
    draft = Draft(project._draft.destination)
    path = draft.root / project.project_path.name
    path.write_bytes(manifest_bytes(data))
    for member, stream in project.source.streams.items():
        if member == removed:
            continue
        target = draft.root / member
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(stream.encode())
    for member, text in additions.items():
        target = draft.root / member
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as out:
            out.write(text)
    candidate = type(project).from_file(path)
    new_design = type(design)(candidate)
    if new_design.top_schematic is not None:
        new_design.schematic_instances()
    design.assert_current()
    prior = {doc.uuid: doc for doc in [design.pcb, *design._sheets] if doc is not None}

    if restored is not None:
        prior[restored.uuid] = restored

    def bind(doc):
        if doc is None:
            return None
        saved = prior.get(doc.uuid)
        if saved is not None:
            saved.__dict__.clear()
            saved.__dict__.update(vars(doc))
            doc = saved
        object.__setattr__(doc, "design", design)
        return doc

    object.__setattr__(project, "source", candidate.source)
    object.__setattr__(project, "_manifest", candidate._manifest)
    object.__setattr__(project, "_candidate", None)
    object.__setattr__(project, "_draft", draft)
    design._pcb = bind(new_design.pcb)
    design._sheets = [bind(sheet) for sheet in new_design._sheets]
    design._model = design._netlist = None
    design.__dict__.pop("library", None)


# Landscape dimensions in millimetres. Pro sheet coordinates use 0.254 mm.
_SIZES = {
    "A0": (1189, 841),
    "A1": (841, 594),
    "A2": (594, 420),
    "A3": (420, 297),
    "A4": (297, 210),
    "A5": (210, 148),
}


def _next_index(profile):
    return max((p["zIndex"] for p in profile["sheets"].values()), default=0) + 1


def remove_page(design, page):
    """Keep the detached page readable through its previous private generation."""
    _, data, _ = _prepare(design.project)
    del data["profile"]["sheets"][page.uuid]
    previous = design.fork()
    member = page._document.atoms[0].path
    _extend(design, data, {}, removed=member)
    object.__setattr__(page, "design", previous)
    page._removed_from = design


def restore_page(design, page):
    """Reattach an unedited page to the end of the originating builder."""
    if getattr(page, "_removed_from", None) is not design:
        raise ValueError("Use project.add_schematic to create a new bound page")
    _, data, _ = _prepare(design.project)
    _, previous, _ = _prepare(page.design.project)
    profile = data["profile"]
    info = previous["profile"]["sheets"][page.uuid]
    info["zIndex"] = _next_index(profile)
    profile["sheets"][page.uuid] = info
    member = page._document.atoms[0].path
    stream = page.design.project.source.streams[member]
    from .transaction import patch

    docs = stream.documents()
    docs[page.uuid] = [
        (
            header,
            {**body, "zIndex": info["zIndex"]} if header["type"] == "META" else body,
        )
        for header, body in docs[page.uuid]
    ]
    _extend(design, data, {member: patch(stream, docs).decode()}, restored=page)
    return page


def add_page(project, page_size, title):
    design, data, stamp = _prepare(project)
    if page_size not in _SIZES or any(i > 9 for i in title.comments):
        raise ValueError("Expected A0–A5 and at most nine comments")
    name = _name(title.title)
    profile = data["profile"]
    additions = {}
    revision = {"source": "", "version": str(stamp), "updateTime": stamp}
    board = design.board_uuid
    folder = "sch/Schematic1"
    if not profile["schematics"]:
        root = _id()
        profile["schematics"][root] = dict(
            revision, uuid=root, name="Schematic1", board=board
        )
        additions[f"{folder}/Schematic1.ecfg"] = _document(
            "SCH",
            root,
            {"title": "Schematic1", "board": board, "source": "", "zIndex": None},
            stamp,
        )
    else:
        root = next(iter(profile["schematics"]))
    uid = _id()
    index = _next_index(profile)
    profile["sheets"][uid] = dict(
        revision, uuid=uid, title=name, schematic_uuid=root, zIndex=index
    )
    meta = {
        "title": name,
        "schematic": root,
        "source": "",
        "zIndex": index,
        "description": "",
    }
    canvas = _record(
        "CANVAS", "CANVAS", {"originX": 0, "originY": 0, "yAxisDirection": "up"}
    )
    page = _document("SCH_PAGE", uid, meta, stamp) + canvas
    symbol, device = _id(), _id()
    part = f"Frame-{page_size}.1"
    common = {"groupId": "", "locked": False, "rotation": 0, "yAxisDirection": "up"}
    page += _record(
        "COMPONENT",
        "frame",
        dict(common, partId=part, zIndex=0, x=0, y=0, isMirror=False, attrs={}),
    )
    fields = {
        "Device": device,
        "Symbol": symbol,
        "Name": part,
        "Designator": "",
        "Title": name,
        "Size": page_size,
        "Date": title.date,
        "Rev": title.rev,
        "Comp": title.company,
        **{f"Comment{i}": text for i, text in title.comments.items()},
    }
    width, height = (mm / 0.254 for mm in _SIZES[page_size])
    for i, (key, value) in enumerate(fields.items(), 1):
        visible = i >= 5 and bool(value)
        page += _record(
            "ATTR",
            f"a{i}",
            dict(
                common,
                partId="",
                zIndex=i,
                parentId="frame",
                key=key,
                value=value,
                keyVisible=visible,
                valueVisible=visible,
                x=width - 320,
                y=-height + 45 + (i - 5) * 14,
                color=None,
                fillColor=None,
                fontFamily=None,
                fontSize=8,
                strikeout=False,
                underline=False,
                italic=False,
                fontWeight=False,
                align="LEFT_MIDDLE",
            ),
        )
    page += _document(
        "DEVICE",
        device,
        {
            "title": part,
            "tags": [],
            "source": "",
            "images": [],
            "attributes": {"Symbol": symbol},
        },
        stamp,
    )
    page += _document(
        "SYMBOL",
        symbol,
        {"title": part, "tags": [], "source": "", "docType": 20, "description": ""},
        stamp,
    )
    page += canvas + _record("PART", part, {"title": part})
    page += _record(
        "RECT",
        "border",
        dict(
            common,
            partId=part,
            zIndex=0,
            dotX1=30,
            dotY1=-30,
            dotX2=width - 30,
            dotY2=30 - height,
            radiusX=0,
            radiusY=0,
            strokeColor=None,
            strokeWidth=1,
            strokeStyle="SOLID",
            fillColor=None,
            fillStyle="NONE",
        ),
    )
    additions[f"{folder}/{name}.esch2"] = page
    _extend(design, data, additions)
    return design._sheets[-1]


_LAYERS = {
    1: ("TOP", "Top Layer"),
    2: ("BOTTOM", "Bottom Layer"),
    3: ("TOP_SILK", "Top Silkscreen Layer"),
    4: ("BOT_SILK", "Bottom Silkscreen Layer"),
    5: ("TOP_SOLDER_MASK", "Top Solder Mask Layer"),
    6: ("BOT_SOLDER_MASK", "Bottom Solder Mask Layer"),
    7: ("TOP_PASTE_MASK", "Top Paste Mask Layer"),
    8: ("BOT_PASTE_MASK", "Bottom Paste Mask Layer"),
    9: ("TOP_ASSEMBLY", "Top Assembly Layer"),
    10: ("BOT_ASSEMBLY", "Bottom Assembly Layer"),
    11: ("OUTLINE", "Board Outline Layer"),
    13: ("DOCUMENT", "Document Layer"),
    14: ("MECHANICAL", "Mechanical Layer"),
    362: ("SUBSTRATE", "Dielectric"),
}


def add_board(project, page_size):
    design, data, stamp = _prepare(project)
    if design.pcb is not None:
        raise ValueError("Project already has a PCB")
    if not isinstance(page_size, str) or not page_size.strip():
        raise ValueError("Invalid board paper")
    uid = _id()
    board = design.board_uuid
    data["profile"]["pcbs"][uid] = {
        "uuid": uid,
        "title": "PCB1",
        "board": board,
        "parent_uuid": "",
        "source": "",
        "version": str(stamp),
        "updateTime": stamp,
    }
    data.setdefault("easyeda_monkey", {}).setdefault("boards", {})[uid] = {
        "paper": page_size
    }
    meta = {
        "title": "PCB1",
        "board": board,
        "parent": "",
        "source": "",
        "zIndex": None,
        "description": "",
    }
    text = _document("PCB", uid, meta, stamp)
    text += _record(
        "CANVAS",
        "CANVAS",
        {
            "originX": 0,
            "originY": 0,
            "unit": "mil",
            "gridXSize": 5,
            "gridYSize": 5,
            "snapXSize": 5,
            "snapYSize": 5,
            "altSnapXSize": 5,
            "altSnapYSize": 5,
            "gridType": "NONE",
            "multiGridType": "NONE",
            "multiGridRatio": 5,
            "highlightValue": 0.5,
            "layerBrightness": "NORMAL",
        },
    )
    for i, (kind, name) in _LAYERS.items():
        color = {1: "#ff0000", 2: "#0000ff"}.get(i, "#cccccc")
        text += _record(
            "LAYER",
            compact(["LAYER", i]),
            {
                "layerType": kind,
                "layerName": name,
                "use": i != 362,
                "show": i != 362,
                "locked": False,
                "activeColor": color,
                "inactiveColor": color,
                "activateTransparency": 1,
                "inactiveTransparency": 1,
            },
        )
    for z, i in enumerate((1, 362, 2), 1):
        dielectric = i == 362
        text += _record(
            "LAYER_PHYS",
            compact(["LAYER_PHYS", i]),
            {
                "material": "FR4" if dielectric else "",
                "thickness": (1.53 if dielectric else 0.035) / 0.0254,
                "permittivity": 4.3 if dielectric else 0,
                "lossTangent": 0,
                "isKeepIsland": not dielectric,
                "zIndex": z,
            },
        )
    for film, fields in (
        ("PASTE", {"testPointTopExpan": -1000, "testPointBotExpan": -1000}),
        (
            "SOLDER",
            {
                "viaTopExpan": -1000,
                "viaBotExpan": -1000,
                "testPointTopExpan": 2,
                "testPointBotExpan": 2,
            },
        ),
    ):
        context = dict(unit="mm", padTopExpan=0, padBotExpan=0, **fields)
        text += _record(
            "RULE",
            compact(["RULE", film, "pad_to_mask_clearance"]),
            {"ruleState": "DEFAULT", "ruleContext": context},
        )
    _extend(design, data, {"pcb/PCB1.epcb2": text})
    return design.pcb
