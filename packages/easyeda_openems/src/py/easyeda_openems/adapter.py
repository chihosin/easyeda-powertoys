"""Snapshot physical copper using the same SDK model as the connectivity audit."""

from collections import defaultdict
from pathlib import Path

import shapely as sh
from easyeda_powertoys import Project
from easyeda_powertoys.copper import CopperBoard
from easyeda_powertoys.eprj3 import inventory
from easyeda_powertoys.geometry import features
from easyeda_powertoys.native import read_check
from shapely.affinity import affine_transform

from .artifacts import digest, load, seal, stage


def board_data(board):
    stack = board.stackup
    if not stack:
        raise ValueError("A dimensioned stack is required")
    x0, _, _, y0 = board.edge.bounds

    def xy(geom):
        return affine_transform(geom, [1, 0, 0, -1, -x0, y0])

    def shape(geom):
        return sh.geometry.mapping(xy(geom))

    nets = defaultdict(list)
    ids = defaultdict(set)
    for net, layer, polygon, name, kind in board.conductors():
        nets[layer, net].append(polygon)
        ids[layer, net].add((kind, name))
    metals = []
    for (layer, net), items in nets.items():
        metal = sh.union_all(items)
        metals.append(
            {
                "layer": layer,
                "net": net,
                "sources": sorted(ids[layer, net]),
                "shape": shape(metal),
                "area_mm2": metal.area,
            }
        )
    plated = {geom.wkb for _, geom, _ in board.walls()}
    holes = [
        {
            "id": f.name,
            "net": f.net,
            "plated": f.geometry.wkb in plated,
            "shape": shape(f.geometry),
        }
        for f in features(board)
        if f.kind == "hole"
    ]
    pads = [
        {
            "id": f"{p.ref}.{p.pin}",
            "net": p.net,
            "local_id": p.local_id,
            "layers": p.layers,
            "xy_mm": [p.center[0] - x0, y0 - p.center[1]],
        }
        for p in board.pads
    ]
    return {
        "unit": "mm",
        "origin_sdk_mm": [x0, y0],
        "axis": "x right, y up, z from bottom copper",
        "edge": shape(board.edge),
        "layer_ids": stack.layers,
        "copper_mm": stack.copper_mm,
        "dielectric_mm": stack.dielectric_mm,
        "metal": metals,
        "holes": holes,
        "pads": pads,
    }


def prepare(path, board, settings, out, check=None):
    project = Project.read(Path(path))
    if board not in project.boards:
        raise ValueError("Unknown board UUID")
    selected = project.board(board)
    if check and len(project.boards) != 1:
        raise ValueError("Receipt requires exactly one board")
    receipt = read_check(Path(check), project) if check else None
    if receipt and receipt["summary"].get("status") not in {"warnings", "passed"}:
        raise ValueError("Failed native check")
    copper = CopperBoard.from_project(project, selected.uuid, evidence=receipt)
    config = load(settings)
    geometry = board_data(copper)
    missing = [
        key
        for key in ("materials", "ports", "mesh", "analysis", "variant")
        if not config.get(key)
    ]
    with stage(out, project.manifest.parent) as folder:
        case = seal(
            folder / "case.json",
            "case",
            source_sha256=project.digest,
            board=selected.uuid,
            pcb=selected.pcb.uuid,
            copper=copper.evidence,
            receipt=receipt
            and {"sha256": receipt["sha256"], "status": receipt["summary"]["status"]},
            geometry=geometry,
            settings=config,
            settings_sha256=digest(config),
            unresolved=missing,
        )
        if inventory(project.manifest.parent) != project.files:
            raise ValueError("Source changed during extraction")
    return case
