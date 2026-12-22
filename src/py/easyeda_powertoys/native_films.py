"""Render a selected EasyEDA PCB using its native Gerber and Excellon films."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import tempfile
import warnings
from html import escape
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING
from zipfile import BadZipFile, ZipFile

from ._desktop import EasyEDAError

if TYPE_CHECKING:
    from .client import Client


_LAYER_FILMS = {
    "top": {
        "copper": ("Gerber_TopLayer.GTL", "TopLayer"),
        "mask": ("Gerber_TopSolderMaskLayer.GTS", "TopSolderMaskLayer"),
        "silk": ("Gerber_TopSilkscreenLayer.GTO", "TopSilkscreenLayer"),
        "paste": ("Gerber_TopPasteMaskLayer.GTP", "TopPasteMaskLayer"),
    },
    "bottom": {
        "copper": ("Gerber_BottomLayer.GBL", "BottomLayer"),
        "mask": ("Gerber_BottomSolderMaskLayer.GBS", "BottomSolderMaskLayer"),
        "silk": ("Gerber_BottomSilkscreenLayer.GBO", "BottomSilkscreenLayer"),
        "paste": ("Gerber_BottomPasteMaskLayer.GBP", "BottomPasteMaskLayer"),
    },
}
_OUTLINE = ("Gerber_BoardOutlineLayer.GKO", "BoardOutlineLayer")
_DRILL_FILMS = {
    "plated": ("Drill_PTH_Through.DRL", "PTH_Through"),
    "non_plated": ("Drill_NPTH_Through.DRL", "NPTH_Through"),
    "via_subset": ("Drill_PTH_Through_Via.DRL", "PTH_Through_Via"),
}
_JOIN_TOLERANCE_MM = 0.01


def _error(message: str) -> EasyEDAError:
    return EasyEDAError("INVALID_NATIVE_FILMS", message)


def _film_manifest(raw: bytes, filename: str, item_count: int) -> dict:
    return {
        "filename": filename,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "objects": item_count,
    }


def _gerber(archive: ZipFile, specification: tuple[str, str], *, stack=None):
    from gerbonara import GerberFile

    filename, layer = specification
    raw = archive.read(filename)
    text = raw.decode("utf-8")
    labels = [line for line in text.splitlines() if line.startswith("G04 Layer:")]
    if labels != [f"G04 Layer: {layer}*"] or not text.rstrip().endswith("M02*"):
        raise _error(
            f"{filename} has a mismatched layer header or missing Gerber terminator."
        )
    if stack is not None:
        prefix = "G04 Layer Configs: "
        headers = [line for line in text.splitlines() if line.startswith(prefix)]
        if len(headers) != 1 or not headers[0].endswith("*"):
            raise _error(f"{filename} lacks a unique stack declaration.")
        try:
            order = tuple(map(int, headers[0][len(prefix) : -1].split(",")))
        except ValueError as exc:
            raise _error(f"Invalid stack declaration in {filename}.") from exc
        if tuple(n for n in order if n in stack) != tuple(stack):
            raise _error(f"{filename} differs from the native copper stack.")
    film = GerberFile.from_string(text, filename=Path(filename))
    if not film.objects:
        raise _error(f"{filename} contains no graphical objects.")
    return film, _film_manifest(raw, filename, len(film.objects))


def _drill(archive: ZipFile, role: str):
    from gerbonara import ExcellonFile

    filename, layer = _DRILL_FILMS[role]
    plated = role != "non_plated"
    classification = "PLATED" if plated else "NON_PLATED"
    raw = archive.read(filename)
    text = raw.decode("utf-8")
    rows = text.splitlines()
    if (
        f";TYPE={classification}" not in rows
        or f";Layer: {layer}" not in rows
        or not text.rstrip().endswith("M30")
    ):
        raise _error(
            f"{filename} has a mismatched drill header or missing Excellon terminator."
        )
    film = ExcellonFile.from_string(text, filename=Path(filename))
    if not film.objects or any(
        obj.aperture.plated is not plated for obj in film.objects
    ):
        raise _error(
            f"{filename} contains no drill objects or its plating data conflicts."
        )
    return film, _film_manifest(raw, filename, len(film.objects))


def _check_outline(film) -> None:
    from gerbonara.graphic_objects import Arc, Line
    from gerbonara.utils import MM

    ends = []
    for row in film.objects:
        if not isinstance(row, (Arc, Line)):
            raise _error("The native board outline includes a non-edge object.")
        primitive = row.as_primitive(MM)
        if not (isinstance(row, Arc) and primitive.is_circle):
            ends.extend(((primitive.x1, primitive.y1), (primitive.x2, primitive.y2)))
    if any(sum(math.dist(p, q) <= _JOIN_TOLERANCE_MM for q in ends) != 2 for p in ends):
        raise _error("The native board outline has open or ambiguous endpoints.")
    (left, bottom), (right, top) = film.bounding_box(unit=MM)
    if (
        not all(map(math.isfinite, (left, bottom, right, top)))
        or left >= right
        or bottom >= top
    ):
        raise _error("The native board outline has no area.")


def _drill_hits(film) -> set[tuple[float, float, float]]:
    from gerbonara.utils import MM

    return {
        (
            round(position.x, 6),
            round(position.y, 6),
            round(MM(hit.aperture.diameter, hit.aperture.unit), 6),
        )
        for hit in film.drills()
        for position in [hit.converted(MM)]
    }


def _read_archive(data: bytes, side: str) -> tuple[str | None, dict]:
    from gerbonara.layers import LayerStack

    layers, metadata = {}, {}
    graphics = _LAYER_FILMS[side]
    required = [graphics[k][0] for k in ("copper", "mask", "silk")]
    required.extend(
        (_OUTLINE[0], _DRILL_FILMS["plated"][0], _DRILL_FILMS["non_plated"][0])
    )
    try:
        with (
            ZipFile(BytesIO(data)) as archive,
            warnings.catch_warnings(record=True) as notices,
        ):
            warnings.simplefilter("always")
            names = [row.filename for row in archive.infolist() if not row.is_dir()]
            if len(set(names)) != len(names):
                raise _error("The native Gerber archive contains duplicate filenames.")
            missing = [name for name in required if name not in names]
            if missing:
                return None, {"missing": missing}
            known_drills = {row[0] for row in _DRILL_FILMS.values()}
            unsupported = sorted(
                name
                for name in names
                if name.lower().endswith(".drl") and name not in known_drills
            )
            if unsupported:
                return None, {"unsupported_drill_films": unsupported}

            for role, specification in graphics.items():
                if specification[0] in names:
                    layers[side, role], metadata[role] = _gerber(archive, specification)
            outline, metadata["outline"] = _gerber(archive, _OUTLINE)
            _check_outline(outline)
            layers["mechanical", "outline"] = outline
            pth, metadata["plated"] = _drill(archive, "plated")
            npth, metadata["non_plated"] = _drill(archive, "non_plated")
            if _DRILL_FILMS["via_subset"][0] in names:
                duplicates, summary = _drill(archive, "via_subset")
                hits = _drill_hits(duplicates)
                if len(hits) != len(duplicates.objects) or not hits <= _drill_hits(pth):
                    raise _error(
                        "Via drill records are not a unique subset of the combined plated file."
                    )
                metadata["via_subset"] = summary | {
                    "included_in": _DRILL_FILMS["plated"][0]
                }
            stack = LayerStack(graphic_layers=layers, drill_pth=pth, drill_npth=npth)
            svg = str(stack.to_pretty_svg(side=side, margin=1))
            # The Gerbonara composite includes the required layers as separate groups.
            groups = [f"l-{side}-{kind}" for kind in ("copper", "mask", "silk")]
            groups.extend(("l-mechanical-outline", "l-drill-0", "l-drill-1"))
            if any(f'id="{group}"' not in svg for group in groups):
                raise _error(
                    "The native film SVG lacks one or more required layer groups."
                )
        ignored = f'Layer "{side} paste" not found.'
        messages = [
            str(notice.message)
            for notice in notices
            if not str(notice.message).startswith(ignored)
        ]
        unexpected = [
            message
            for message in messages
            if not re.fullmatch(
                r'Drill_[A-Za-z_]+\.DRL:\d+ "G90": G90 header statement found after end of header',
                message,
            )
        ]
        if unexpected:
            return None, {"parser_warnings": unexpected}
        return svg, {"films": metadata, "parser_warnings": messages}
    except EasyEDAError:
        raise
    except (
        BadZipFile,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        IndexError,
        AttributeError,
        OverflowError,
    ) as error:
        raise _error(f"Cannot read native Gerber or drill data. {error}") from error


def read_native_films(data: bytes, side: str) -> tuple[str | None, dict]:
    """Read a captured Pro archive offline. Return the native composite and evidence."""
    if side not in _LAYER_FILMS:
        raise EasyEDAError("INVALID_SIDE", "Select top or bottom.")
    svg, report = _read_archive(data, side)
    return svg, {
        "source": "native_gerber",
        "side": side,
        "archive_sha256": hashlib.sha256(data).hexdigest(),
        **report,
    }


def render_native_films(
    client: Client,
    session: str,
    *,
    project: str,
    board: str,
    pcb: str,
    side: str,
    output: str | Path,
) -> dict:
    """Export and render a verified set of native Gerber and drill files."""
    try:
        import gerbonara  # noqa: F401
    except ImportError as error:
        raise EasyEDAError(
            "FILMS_DEPENDENCY",
            "Install easyeda-powertoys[films] to render native PCB films.",
        ) from error
    if side not in _LAYER_FILMS:
        raise EasyEDAError("INVALID_SIDE", "Select top or bottom.")
    path = Path(output).expanduser().absolute()
    if path.suffix.lower() != ".svg":
        raise EasyEDAError(
            "INVALID_OUTPUT", "Native films require an .svg output path."
        )
    target = {"project": project, "board": board, "pcb": pcb}
    native = client._invoke(session, "native_films.js", target)
    result = {"target": target, "side": side, "source": "native_gerber"}
    if native.get("status") == "empty":
        return {**result, "status": "incomplete", "missing": ["native_gerber_archive"]}
    if native.get("status") != "exported" or native.get("target") != target:
        raise EasyEDAError(
            "TARGET_MISMATCH",
            "Native Gerber response does not confirm the selected PCB.",
        )
    try:
        data = base64.b64decode(native["zip_base64"], validate=True)
    except (KeyError, ValueError, TypeError) as error:
        raise _error("Native Gerber response contains invalid archive data.") from error
    if not data or len(data) != native.get("byte_count"):
        raise _error("Native Gerber response has an incorrect archive byte count.")
    svg, report = read_native_films(data, side)
    result.update(client_version=native.get("client_version"), **report)
    if svg is None:
        return {**result, "status": "incomplete"}

    start = svg.index(">", svg.index("<svg")) + 1
    metadata = escape(json.dumps(result, ensure_ascii=False, allow_nan=False))
    svg = (
        svg[:start]
        + f'\n<metadata id="easyeda-native-films">{metadata}</metadata>'
        + svg[start:]
    )
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", dir=path.parent, encoding="utf-8", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(svg)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {**result, "status": "complete", "path": path.as_posix()}
