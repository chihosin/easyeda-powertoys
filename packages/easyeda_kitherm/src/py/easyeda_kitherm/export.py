"""Build, reopen and publish a portable analysis directory."""

import hashlib
import json
import math
from collections.abc import Mapping
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from easyeda_powertoys.transaction import publish_directory

from ._vendor import KITHERM_COMMIT, KITHERM_VERSION
from ._vendor.kitherm import project as P
from .adapter import _read
from .snapshot import verify_snapshot, write_snapshot


def _positive(name, value):
    if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be positive and finite")


def _settings(data, power, ambient_c, h):
    if not isinstance(power, Mapping) or not power:
        raise ValueError("Supply at least one heat source in watts")
    _positive("Convection coefficient", h)
    if (
        type(ambient_c) not in (float, int)
        or not math.isfinite(ambient_c)
        or ambient_c <= -273.15
    ):
        raise ValueError("Invalid ambient temperature")
    board = data.board
    settings = P.default_project(board.path, board)
    settings["geometry"]["copper_source"] = "builtin"
    settings["ambient_C"] = ambient_c
    settings["boundaries"] = [
        {
            "name": "External convection",
            "type": "convection",
            "h": h,
            "h_mode": "fixed",
            "surfaces": list(P.SURFACES),
        }
    ]
    groups = set()
    for ref, watts in power.items():
        fp = board.footprint(ref)
        if (
            not fp
            or ref in data.dnp
            or not any(
                p.type != "np_thru_hole" and fp.layer in p.layers for p in fp.pads
            )
        ):
            raise ValueError(f"Unknown, DNP or no mounting-side contact: {ref}")
        name = P.safe(ref)
        if name in groups:
            raise ValueError(f"Conflicting KiTherm heat-source group at {ref}")
        groups.add(name)
        _positive(f"Power at {ref}", watts)
        settings["sources"].append(P.new_source(fp, power=watts))
    return settings


def export_project(
    manifest,
    destination,
    *,
    power,
    ambient_c,
    h,
    board=None,
    check=None,
    approximate_slots=False,
    solve=None,
):
    """Publish to a fresh directory. Power is dissipated W per ref, h is W/(m² K)."""
    if solve is not None and solve not in P.METHODS:
        raise ValueError("Expected solve='mesh' or solve='voxel'")
    dest = Path(destination)
    if dest.is_symlink() or dest.exists():
        raise FileExistsError(f"Destination already exists: {dest}")
    dest = dest.parent.resolve(strict=True) / dest.name
    data = _read(manifest, board, check, approximate_slots)
    if any(parent.samefile(data.project.manifest.parent) for parent in dest.parents):
        raise ValueError("Choose a destination outside the source project")
    model = data.board
    settings = _settings(data, power, ambient_c, h)
    if solve is not None:
        settings["method"] = solve
        settings["solver"]["engine"] = "own"
    with TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp)
        path = stage / model.path
        write_snapshot(path, model, data.masks)
        config = P.save(settings, P.project_path_for(path))
        reopened = P.load(config)
        if any(reopened.get(k) != value for k, value in settings.items()):
            raise ValueError("KiTherm changed thermal settings on reload")
        actual = P.load_board(reopened)
        verify_snapshot(model, actual, data.masks)
        errors = P.validate(reopened, actual)
        if errors:
            raise ValueError("KiTherm rejected the project: " + " | ".join(errors))
        report = {
            "project_sha256": data.project.digest,
            "board_uuid": data.uuid,
            "pcb_uuid": data.pcb_uuid,
            "native_check_sha256": data.check_sha256,
            "copper": data.copper,
            "kitherm": KITHERM_VERSION,
            "kitherm_commit": KITHERM_COMMIT,
            "easyeda_powertoys": version("easyeda-powertoys"),
            "easyeda_kitherm": version("easyeda-kitherm"),
            "layers": model.copper_layers(),
            "thickness_mm": model.thickness,
            "cutouts": len(model.outline) - 1,
            "footprints": len(model.footprints),
            "pads": sum(len(f.pads) for f in model.footprints),
            "vias": len(model.vias),
            "tracks": len(model.tracks),
            "zones": len(model.zones),
            "mask_openings": len(data.masks),
            "warnings": model.warnings,
            "files": {
                p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (path, config)
            },
        }
        if solve is not None:
            from .solver import run

            result = run(config)
            report["solver"] = {"method": solve, "results": result}
            report["files"][result] = hashlib.sha256(
                (stage / result).read_bytes()
            ).hexdigest()
        (stage / "conversion.json").write_text(
            json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        data.check_source()
        publish_directory(stage, dest)
    return dest / config.name
