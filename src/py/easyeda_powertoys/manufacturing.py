"""Export assembly tables and native manufacturing films from one verified design."""

import base64
import csv
import hashlib
import io
import json
import math
import os
import tempfile
from importlib import import_module
from pathlib import Path
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from ._desktop import EasyEDAError
from ._snapshot import _nm, _number
from .assembly_tables import assembly_tables, validate_variant
from .circuit import _closed_project
from .native_films import _drill, _drill_hits, _read_archive
from .routing import _candidate_id, route_status, verify_route_delivery


def decode_exports(native):
    data = {}
    for name in ("gerber", "bom", "placements"):
        try:
            record = native["files"][name]
            blob = base64.b64decode(record["base64"], validate=True)
            if not blob or len(blob) != record["byte_count"]:
                raise ValueError("Empty or truncated")
        except (TypeError, KeyError, ValueError) as error:
            raise EasyEDAError(
                "INCOMPLETE_EXPORT", f"Missing or invalid native {name}."
            ) from error
        data[name] = blob
    return data


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _json(data):
    return (
        json.dumps(data, sort_keys=True, allow_nan=False, ensure_ascii=False, indent=2)
        + "\n"
    ).encode()


def _csv(rows, fields):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode("utf-8-sig")


def _expected_drills(board):
    """Round through holes and round multilayer mounting cutouts from the route readback."""
    origin = board["origin"]
    holes = {"plated": [], "non_plated": []}

    def append(role, x, y, diameter):
        holes[role].append(
            (
                (x - origin["offsetX"]) * 0.0254,
                (y - origin["offsetY"]) * 0.0254,
                diameter * 0.0254,
            )
        )

    for pad in board["pads"]:
        hole = pad["Hole"]
        if hole is not None:
            if pad["Layer"] != 12 or len(hole) != 2 or hole[0] != "ROUND":
                raise EasyEDAError(
                    "UNSUPPORTED_DRILL", f"Unqualified pad drill {pad['PrimitiveId']}."
                )
            append(
                "plated" if pad["Metallization"] else "non_plated",
                pad["X"],
                pad["Y"],
                hole[1],
            )
    for via in board["vias"]:
        if via["ViaType"] != 0:
            raise EasyEDAError(
                "UNSUPPORTED_DRILL", f"Unqualified via {via['PrimitiveId']}."
            )
        append("plated", via["X"], via["Y"], via["HoleDiameter"])
    for row in board["holes"]:
        paths = row["path"]
        if (
            row["Layer"] != 12
            or len(paths) != 1
            or len(paths[0]) != 4
            or paths[0][0] != "CIRCLE"
        ):
            raise EasyEDAError(
                "UNSUPPORTED_DRILL", f"Unqualified mounting hole {row['PrimitiveId']}."
            )
        _, x, y, r = paths[0]
        append("non_plated", x, y, 2 * r)
    return holes


def _films(data, board):
    output, reports = {}, {}
    for side in ("top", "bottom"):
        svg, report = _read_archive(data, side)
        if svg is None:
            raise EasyEDAError("INCOMPLETE_FILMS", f"{side}: {report}")
        if (
            any(pad["Layer"] == (1 if side == "top" else 2) for pad in board["pads"])
            and "paste" not in report["films"]
        ):
            raise EasyEDAError(
                "INCOMPLETE_FILMS", f"Missing {side} paste for the SMD board."
            )
        output[side + ".svg"] = svg.encode()
        reports[side] = report["films"]
    counts = {}
    with ZipFile(io.BytesIO(data)) as archive:
        for role, expected in _expected_drills(board).items():
            film, metadata = _drill(archive, role)
            actual = list(_drill_hits(film))
            if len(actual) != metadata["objects"] or len(actual) != len(expected):
                raise EasyEDAError(
                    "DRILL_MISMATCH", f"{role} count, repeated hit or unsupported slot."
                )
            for hit in expected:
                # The flattened native pad API rounds board coordinates to 0.1 mil.
                matching = [
                    i
                    for i, values in enumerate(actual)
                    if math.dist(hit[:2], values[:2]) <= 0.002
                    and abs(hit[2] - values[2]) <= 0.00005
                ]
                if len(matching) != 1:
                    raise EasyEDAError(
                        "DRILL_MISMATCH", f"{role}: expected unique drill at {hit} mm."
                    )
                actual.pop(matching[0])
            counts[role] = len(expected)
    return output, reports, counts


def _assembly_csv(bom, pnp):
    return {
        "bom.csv": _csv(
            bom, ["Designator", "Quantity", "Comment", "Footprint", "LCSC Part #"]
        ),
        "placements.csv": _csv(
            pnp, ["Designator", "Layer", "Mid X", "Mid Y", "Rotation"]
        ),
    }


def _route_components(board):
    """Map sealed route poses in mil to the canvas-relative assembly snapshot."""
    origin = board["origin"]
    x = _number(origin["offsetX"], "origin X")
    y = _number(origin["offsetY"], "origin Y")
    components = {}
    for row in board["components"]:
        ref = row["Designator"]
        if ref in components:
            raise ValueError(f"Duplicate route designator {ref}")
        components[ref] = {
            "footprint": row["Footprint"],
            "rotation": row["Rotation"],
            "side": {1: "top", 2: "bottom"}[row["Layer"]],
            "x_nm": _nm(_number(row["X"], "component X") - x),
            "y_nm": _nm(_number(row["Y"], "component Y") - y),
        }
    return components


def _check_members(files, report, board):
    expected, films, drills = _films(files["gerber.zip"], board)
    for key in ("board", "pcb"):
        if report["target"][key] != report["binding"][key]:
            raise ValueError(f"Native export target differs for {key}")
    bom, pnp = assembly_tables(
        report["binding"]["variant"],
        files["native/bom.tsv"],
        files["native/placements.tsv"],
        _route_components(board),
    )
    expected.update(_assembly_csv(bom, pnp))
    for name, data in expected.items():
        if files[name] != data:
            raise ValueError(f"{name} differs from the native exports")
    for key, rows in (
        ("films", films),
        ("drills", drills),
        ("procurement", bom),
        ("placements", pnp),
    ):
        if _json(report[key]) != _json(rows):
            raise ValueError(f"Manifest {key} differs from the native exports")


def _check_archive(path, binding, *, board=None):
    required = {
        "bom.csv",
        "placements.csv",
        "gerber.zip",
        "top.svg",
        "bottom.svg",
        "native/bom.tsv",
        "native/placements.tsv",
    }
    try:
        with ZipFile(path) as archive:
            report = json.loads(archive.read("manifest.json"))
            entries = report["files"]
            if (
                report["binding"] != binding
                or not isinstance(entries, dict)
                or set(entries) != required
                or sorted(archive.namelist()) != sorted(required | {"manifest.json"})
            ):
                raise ValueError("Delivery binding or file inventory differs")
            drc = report["native_drc"]
            if (
                not isinstance(drc, dict)
                or drc.get("state") != "passed"
                or drc.get("totalCount") != 0
                or drc.get("failedItems") != 0
                or drc.get("violations") != []
            ):
                raise ValueError(
                    "The manufacturing DRC is incomplete or has violations"
                )
            files = {}
            for name, entry in entries.items():
                data = archive.read(name)
                if (
                    _sha(data) != entry["sha256"]
                    or len(data) != entry["bytes"]
                    or not data
                ):
                    raise ValueError(f"Missing or changed {name}")
                files[name] = data
            if board is not None:
                _check_members(files, report, board)
            return report
    except (
        KeyError,
        TypeError,
        ValueError,
        OSError,
        BadZipFile,
        RuntimeError,
    ) as error:
        raise EasyEDAError(
            "PACKAGE_CONFLICT", f"Invalid manufacturing archive {path}: {error}"
        ) from error


def export_package(client, *, candidate, project, variant, out, verify_only=False):
    """Publish one factory ZIP and retain an existing complete archive on failure."""
    validate_variant(variant)
    try:
        import_module("gerbonara")
    except ImportError as error:
        raise EasyEDAError(
            "MISSING_DEPENDENCY", "Install easyeda-powertoys[production] to export."
        ) from error
    path = Path(project).expanduser().absolute()
    job = Path(candidate).expanduser().resolve()
    dest = Path(out).expanduser().absolute()
    if (
        dest.suffix.lower() != ".zip"
        or dest.is_symlink()
        or dest.resolve().is_relative_to(path.parent.resolve())
        or dest.resolve().is_relative_to(job)
    ):
        raise EasyEDAError(
            "OUTPUT_CONFLICT",
            "Supply a separate ZIP outside the editable project and routing job.",
        )
    receipt = verify_route_delivery(candidate=job, project=path)
    binding = {k: receipt[k] for k in ("candidate_id", "project_sha256")}
    binding.update(
        board=receipt["target"]["board"], pcb=receipt["target"]["pcb"], variant=variant
    )
    status = route_status(job)
    if _candidate_id(status) != binding["candidate_id"]:
        raise EasyEDAError("STALE_ARTIFACT", "The routing candidate changed.")
    entry = status["artifacts"]["after"]
    sealed = (job / entry["file"]).read_bytes()
    if _sha(sealed) != entry["sha256"]:
        raise EasyEDAError("STALE_ARTIFACT", "The reopened routing evidence changed.")
    try:
        board = json.loads(sealed)
        if not isinstance(board, dict):
            raise TypeError("Expected a board object")
    except (ValueError, TypeError) as error:
        raise EasyEDAError("STALE_ARTIFACT", "Invalid routing evidence.") from error
    if verify_only or dest.exists():
        report = _check_archive(dest, binding, board=board)
        return {
            "status": "verified" if verify_only else "already_exported",
            "path": str(dest),
            "binding": binding,
            "exports": 0,
            "files": report["files"],
        }

    with _closed_project(client, path, require_half_offline=True) as session:
        target = {
            "project": client.inspect_project(session)["project"]["uuid"],
            "board": binding["board"],
            "pcb": binding["pcb"],
        }
        snapshot = client.snapshot(session, **target)
        if snapshot.get("status") != "complete":
            raise EasyEDAError(
                "INCOMPLETE_DESIGN",
                "Complete pad/component/board readback is required.",
            )
        native = client._invoke(
            session, "native_films.js", {"operation": "manufacture", **target}
        )
        after = client.snapshot(session, **target)
        if (
            after["digest"] != snapshot["digest"]
            or native.get("target") != target
            or native.get("status") != "exported"
        ):
            raise EasyEDAError(
                "DESIGN_CHANGED", "The board or design changed during export."
            )
    data = decode_exports(native)
    components = snapshot["sections"]["components"]["data"]
    indexed = {c["designator"]: c for c in components}
    if len(indexed) != len(components):
        raise EasyEDAError("INVALID_ASSEMBLY", "Duplicate native designators.")
    bom, pnp = assembly_tables(variant, data["bom"], data["placements"], indexed)
    files, films, drills = _films(data["gerber"], board)
    files.update(
        {
            **_assembly_csv(bom, pnp),
            "native/bom.tsv": data["bom"],
            "native/placements.tsv": data["placements"],
            "gerber.zip": data["gerber"],
        }
    )
    report = {
        "binding": binding,
        "target": target,
        "client_version": native["client_version"],
        "native_drc": native["drc"],
        "design_digest": snapshot["digest"],
        "native_export_calls": {"BOM": 1, "PnP": 1, "Gerber": 1},
        "films": films,
        "drills": drills,
        "procurement": bom,
        "placements": pnp,
        "files": {
            name: {"bytes": len(blob), "sha256": _sha(blob)}
            for name, blob in files.items()
        },
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as stage:
        archivepath = Path(stage) / "manufacturing.zip"
        with ZipFile(archivepath, "w", compression=ZIP_DEFLATED) as archive:
            for name, blob in files.items():
                archive.writestr(name, blob)
            archive.writestr("manifest.json", _json(report))
        _check_archive(archivepath, binding, board=board)
        verify_route_delivery(candidate=job, project=path)
        try:
            os.link(archivepath, dest)
        except FileExistsError:
            report = _check_archive(dest, binding, board=board)
    return {
        "status": "exported",
        "path": str(dest),
        "binding": binding,
        "exports": 3,
        "drills": drills,
        "files": report["files"],
    }
