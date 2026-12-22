"""3D geometry and model binding at the public saved-project boundary."""

import hashlib
import json
import struct
from pathlib import Path

import pytest
from easyeda_powertoys import Project
from easyeda_powertoys.fab.solid import Options, export_model
from easyeda_powertoys.fab.solid.models import parse_obj
from test_pcb import board, row

OBJ = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nf 1 3 2\nf 1 2 4\nf 1 4 3\nf 2 3 4\n"


def saved(tmp_path: Path):
    src = board(tmp_path / "board")
    path = src.manifest.parent / "b.epcb2"
    text = path.read_text().splitlines(keepends=True)
    text.insert(1, row("META", None, title="Offset"))
    for i, kind in [(1, "TOP"), (2, "BOTTOM")]:
        text = [
            s.replace('"layerType":"TEST"', f'"layerType":"{kind}"')
            if f'"layerName":"L{i}"' in s
            else s
            for s in text
        ]
    for n, kind in [(5, "MASK"), (6, "MASK"), (11, "OUTLINE"), (360, "SUBSTRATE")]:
        text.append(
            row(
                "LAYER", (n,), layerType=kind, layerName=f"L{n}", use=True, locked=False
            )
        )
    for index, (n, mils) in enumerate([(5, 0.5), (1, 1), (360, 60), (2, 1), (6, 0.5)]):
        text.append(row("LAYER_PHYS", (n,), thickness=mils, zIndex=index))
    text.append(
        row("POLY", "edge", layerId=11, path=["R", -500, 200, 1000, 500, 0, 0], width=1)
    )
    text.append(
        row("ATTR", "model", parentId="o", key="3D Model", value="part|revision2")
    )
    text.append(
        row(
            "ATTR",
            "tx",
            parentId="o",
            key="3D Model Transform",
            value="40,20,0,0,0,0,0,0,0",
        )
    )
    path.write_text(
        "".join(text).replace('"valueVisible":true', '"valueVisible":false')
    )
    return Project.read(src.manifest)


def fixture(tmp_path):
    obj = tmp_path / "q.obj"
    obj.write_bytes(OBJ)
    spec = {
        "file": "q.obj",
        "sha256": hashlib.sha256(OBJ).hexdigest(),
        "scale": [2, 1, 1],
        "offset_mm": [1, 3, 0.5],
        "rotation_deg": [0, 0, 90],
        "transform": "40,20,0,0,0,0,0,0,0",
    }
    models = tmp_path / "map.json"
    models.write_text(json.dumps({"part|revision2": spec}))
    return models


def test_assembly_shape_and_units(tmp_path):
    project = saved(tmp_path)
    opts = Options(texture_max_size=128, require_models=True)
    data, report = export_model(project, "glb", models=fixture(tmp_path), options=opts)
    assert report["height_mm"] == pytest.approx(63 * 0.0254)
    assert report["slots"] == report["holes"] == 2
    magic, version, length, n, kind = struct.unpack_from("<4sIII4s", data)
    assert (magic, version, length, kind) == (b"glTF", 2, len(data), b"JSON")
    doc = json.loads(data[20 : 20 + n])
    assert report["texture_px"] == [128, 64] and data.count(b"\x89PNG") == 2
    node = doc["nodes"][-1]
    assert node["name"] == "U1" and node["extras"]["side"] == "bottom"
    prim = doc["meshes"][node["mesh"]]["primitives"][0]
    pos = doc["accessors"][prim["attributes"]["POSITION"]]
    assert pos["min"] == pytest.approx(
        [(-7.62 + 3) * 0.001, -0.0015, -(17.272 + 1) * 0.001]
    )
    assert pos["max"] == pytest.approx([(-7.62 + 5) * 0.001, -0.0005, -17.272 * 0.001])
    data, report = export_model(
        project,
        "step",
        models=fixture(tmp_path),
        variant={"name": "pilot", "parts": {"U1": {"fit": "dnp"}}},
    )
    assert report["components"][0]["status"] == "dnp"
    assert b"PRODUCT('U1'" not in data and b"AP242_MANAGED_MODEL" in data


def test_revision_and_missing(tmp_path):
    p = saved(tmp_path)
    models = fixture(tmp_path)
    for option, status in [
        (Options(), "unresolved"),
        (Options(embedded_only=True), "not_embedded"),
        (Options(exclude_component_models=["u*"]), "excluded"),
    ]:
        data, info = export_model(p, "step", options=option)
        assert info["components"][0]["status"] == status and b"PRODUCT('U1'" not in data
    with pytest.raises(ValueError, match="Unresolved"):
        export_model(p, "step", options=Options(require_models=True))
    models.write_text(models.read_text().replace("revision2", "revision1"))
    assert (
        export_model(p, "step", models=models)[1]["components"][0]["status"]
        == "unresolved"
    )
    models = fixture(tmp_path)
    (tmp_path / "q.obj").write_bytes(OBJ + b"\n")
    with pytest.raises(ValueError, match="digest"):
        export_model(p, "step", models=models)
    models.write_text(models.read_text().replace("40,20", "10,20"))
    with pytest.raises(ValueError, match="binding"):
        export_model(p, "step", models=models)
    with pytest.raises(ValueError, match="closed"):
        list(parse_obj(OBJ[:-8]))


def test_fixture_and_cut(tmp_path):
    p = saved(tmp_path)
    data, cut = export_model(
        p, "pcb-layer-step", options=Options(layer="B.Cu", thickness_mm=0.05, z_mm=-2)
    )
    assert b"SI_UNIT(.MILLI.,.METRE.)" in data and b"FACE_BOUND(" in data
    assert cut["layers"][1]["z_mm"] == pytest.approx([-2, -1.95])
    _, overlay = export_model(
        p,
        "pcb-layer-step",
        options=Options(
            drill_hole_mode="overlay",
            drill_hole_shape="ring",
            drill_plated_ring_shape="pad",
        ),
    )
    assert overlay["layers"][-1]["name"] == "PTH"
    assert cut["layers"][1]["area_mm2"] < overlay["layers"][1]["area_mm2"]
    with pytest.raises(ValueError, match="layer"):
        export_model(p, "pcb-layer-step", options=Options(layer="INNER_58"))


@pytest.mark.parametrize(
    "opts",
    [
        {"arc_segments": 3},
        {"mask_opacity": -1},
        {"texture_ppm": float("nan")},
        {"compression": "draco"},
        {"z_mm": float("inf")},
        {"thickness_mm": 0},
        {"texture_max_size": 9999},
    ],
)
def test_fail_closed(opts):
    with pytest.raises(ValueError):
        Options(**opts)


def test_cutout_uses_path_diameter_not_graphic_stroke():
    from easyeda_powertoys.fab import FabView, Item
    from easyeda_powertoys.fab.paths import aperture
    from easyeda_powertoys.fab.solid import Layout

    outline = Item("profile", "outline", (aperture(0, 0, 10, 10, 0, "RECT"),))
    hole = Item(
        "mount",
        "cutout",
        (aperture(0, 0, 3, 3, 0, "ROUND"),),
        width=0.0254,
        plated=False,
    )
    view = FabView({"BOARD_OUTLINE": [outline], "DRILLS": [hole], "SLOTS": []})
    shape = Layout(view, Options()).holes[0][1]
    assert shape.bounds == pytest.approx((-1.5, -1.5, 1.5, 1.5))


def test_glb_rounded_wall_does_not_split_cap():
    from collections import Counter
    from types import SimpleNamespace

    from easyeda_powertoys.fab.solid.glb import _triangles
    from shapely import Polygon

    outline = [(0, 0), (80, 0), (80.0000001, 0), (80, 10), (0, 10)]
    hole = [(70, 2), (70, 5), (72, 5), (72, 2)]
    layer = SimpleNamespace(polygons=[Polygon(outline, [hole])], top=1.6, bottom=0)
    edges = Counter()
    for points, _ in _triangles(layer):
        encoded = [struct.pack("<3f", *(v * 0.001 for v in p)) for p in points]
        assert len(set(encoded)) == 3
        edges.update(zip(encoded, encoded[1:] + encoded[:1]))
    assert len(edges) == 96
    assert all(n == edges[b, a] == 1 for (a, b), n in edges.items())
    layer.polygons = [Polygon([(80, 0), (80.0000001, 0), (80, 10)])]
    with pytest.raises(ValueError, match="GLB precision"):
        list(_triangles(layer))
