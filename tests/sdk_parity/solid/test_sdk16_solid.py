"""Object-bound 3D output, checked directly against payload coordinates."""

import json
import re
import struct
from pathlib import Path
from runpy import run_path

import pytest
from easyeda_powertoys import EasyEDADesign
from easyeda_powertoys.fab.solid import Options, export_model


@pytest.fixture
def case(tmp_path, monkeypatch):
    # Share the existing synthetic slot, PCB and calibrated OBJ fixtures.
    tests = Path(__file__).parents[2]
    monkeypatch.syspath_prepend(str(tests))
    helpers = run_path(str(tests / "test_solid.py"))
    project = helpers["saved"](tmp_path)
    design = EasyEDADesign.from_file(project.manifest)
    return project, design, helpers["fixture"](tmp_path)


def vertices(glb):
    magic, ver, size, n, kind = struct.unpack_from("<4sIII4s", glb)
    assert (magic, ver, size, kind) == (b"glTF", 2, len(glb), b"JSON")
    doc = json.loads(glb[20 : 20 + n])
    length, kind = struct.unpack_from("<I4s", glb, 20 + n)
    assert kind == b"BIN\0" and 28 + n + length == len(glb)
    result = {}
    for node in doc["nodes"]:
        pts = []
        for prim in doc["meshes"][node["mesh"]]["primitives"]:
            acc = doc["accessors"][prim["attributes"]["POSITION"]]
            assert (acc["componentType"], acc["type"]) == (5126, "VEC3")
            view = doc["bufferViews"][acc["bufferView"]]
            offset = 28 + n + view.get("byteOffset", 0) + acc.get("byteOffset", 0)
            for i in range(acc["count"]):
                x, z, ny = struct.unpack_from("<fff", glb, offset + 12 * i)
                pts.append((1000 * x, -1000 * ny, 1000 * z))
        result[node["name"]] = pts
    return result


def points(step):
    assert b"SI_UNIT(.MILLI.,.METRE.)" in step
    return {
        tuple(map(float, xyz.split(b",")))
        for xyz in re.findall(rb"CARTESIAN_POINT\('',\(([^)]+)\)\)", step)
    }


@pytest.mark.parametrize("kind", ["glb", "step", "pcb-layer-step"])
def test_saved_objects_match_existing_export(case, kind):
    project, design, models = case
    opts = Options(texture_max_size=128)
    expected = export_model(project, kind, models=models, options=opts)
    for source in (design.project, design, design.pcb):
        assert export_model(source, kind, models=models, options=opts) == expected
    assert design.pcb.export_model(kind, models=models, options=opts) == expected
    assert design.updates() == {}


def test_calibrated_bottom_pose_and_board_extents(case):
    _, design, models = case
    opts = Options(texture_max_size=128, require_models=True)
    glb, report = export_model(design.pcb, "glb", models=models, options=opts)
    xyz = vertices(glb)
    # Native canvas-relative anchor (-7.62, 17.272), flipped at +90 degrees.
    # The fixture applies local X scale 2, local Z rotation +90 and XYZ offset.
    expected = [
        (-4.62, 18.272, -0.5),
        (-2.62, 18.272, -0.5),
        (-4.62, 17.272, -0.5),
        (-4.62, 18.272, -1.5),
    ]
    step, info = export_model(design, "step", models=models, options=opts)
    solids = points(step)
    for v in expected:
        assert v in solids
        assert any(p == pytest.approx(v, abs=2e-6) for p in xyz["U1"])
    assert len(xyz["U1"]) == 12
    dimensions = [max(col) - min(col) for col in zip(*xyz["Board"])]
    assert dimensions == pytest.approx([25.4, 12.7, 63 * 0.0254], abs=2e-6)
    assert info["height_mm"] == report["height_mm"] == pytest.approx(63 * 0.0254)


def test_variant_omits_model_and_keeps_diagnostics(case):
    _, design, models = case
    variant = {"name": "bare", "parts": {"U1": {"fit": "dnp"}}}
    data, info = export_model(
        design.pcb,
        "glb",
        models=models,
        options=Options(texture_max_size=128),
        variant=variant,
    )
    assert "U1" not in vertices(data)
    assert info["variant"] == "bare" and info["components"][0]["status"] == "dnp"


def test_missing_or_stale_revision_is_named(case):
    _, design, models = case
    models.write_text(models.read_text().replace("revision2", "revision1"))
    data, info = export_model(
        design.pcb, "glb", models=models, options=Options(texture_max_size=128)
    )
    assert info["components"][0]["status"] == "unresolved" and "U1" not in vertices(
        data
    )
    with pytest.raises(ValueError, match=r"Unresolved.*U1.*part\|revision2"):
        export_model(
            design.pcb, "step", models=models, options=Options(require_models=True)
        )
    with pytest.raises(ValueError, match=r"Unresolved.*U1"):
        export_model(design.pcb, "step", options=Options(require_models=True))


@pytest.mark.parametrize("key", ["file", "sha256", "transform"])
def test_incomplete_binding_fails_with_designator(case, key):
    _, design, models = case
    spec = json.loads(models.read_bytes())
    del spec["part|revision2"][key]
    models.write_text(json.dumps(spec))
    with pytest.raises(ValueError, match="U1"):
        export_model(design, "step", models=models)


def test_saved_board_mismatch_and_staleness(case):
    _, design, _ = case
    with pytest.raises(ValueError):
        export_model(design.pcb, "step", board="other")
    path = design.pcb.source_path
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError):
        export_model(design.pcb, "step")


def test_pending_edits_cannot_export_an_old_board(case):
    from easyeda_powertoys import NetRef, Segment

    _, design, _ = case
    board = design.pcb
    board.authorize(nets=["D+"])
    board.add_object(Segment(0, 0, 1, 1, 0.2, "F.Cu", NetRef(name="D+")))
    with pytest.raises(ValueError, match="pending"):
        board.export_model("glb")
    board.discard_geometry()
    assert board.export_model("step")[0].startswith(b"ISO-10303-21;")
