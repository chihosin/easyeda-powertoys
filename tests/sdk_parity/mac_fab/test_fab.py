"""Saved board -> named in-memory outputs -> protected files."""

import csv
import os
from pathlib import Path
from runpy import run_path
from xml.etree import ElementTree as ET

import pytest
from easyeda_powertoys import EasyEDAPcb
from easyeda_powertoys.fab.ipc2581 import read_ipc2581
from gerbonara import ExcellonFile, GerberFile


@pytest.fixture
def pcb(tmp_path, monkeypatch):
    tests = Path(__file__).parents[2]
    monkeypatch.syspath_prepend(str(tests))
    project = run_path(str(tests / "test_solid.py"))["saved"](tmp_path)
    path = project.manifest.parent / "b.epcb2"
    path.write_bytes(
        path.read_bytes().replace(
            b'"docType":"PCB"', b'"docType":"PCB","updateTime":1712000000000'
        )
    )
    return EasyEDAPcb(project.manifest)


def test_view_files_and_safe_writes(pcb, tmp_path):
    fab = pcb.fab(stem="lot")
    assert fab.view(geometry="saved") is fab.view
    assert fab.svg(["TOP"]) == pcb.fabrication().svg(["TOP"])
    assert fab.view.layers["TOP"]
    board = fab.to_svg(
        layers=["top", "PROFILE"], mirror=True, layer_colours={"TOP": "#cc5000"}
    )["lot.svg"]
    assert board.role == "board_svg" and board.count
    assert "#cc5000" in board.text and ET.fromstring(board.data).tag.endswith("svg")
    files = fab.to_layer_svgs(layers=["TOP", "bottom", "PROFILE"])
    assert list(files) == ["lot_TOP.svg", "lot_BOTTOM.svg", "lot_PROFILE.svg"]
    assert files["lot_PROFILE.svg"].key == "PROFILE"
    source = tmp_path / "board"
    with pytest.raises(ValueError):
        files.write(source / "out")
    (tmp_path / "alias").symlink_to(source)
    with pytest.raises(ValueError):
        files.write(tmp_path / "alias")
    out = tmp_path / "out"
    out.mkdir()
    existing = out / "lot_BOTTOM.svg"
    existing.write_text("old")
    with pytest.raises(FileExistsError):
        files.write(out)
    assert list(out.iterdir()) == [existing]
    result = files.write(out, overwrite=True)
    assert result == tuple(out / name for name in files)
    assert all(path.read_bytes() == files[path.name].data for path in result)
    existing.unlink()
    existing.symlink_to(source / "b.epcb2")
    with pytest.raises(ValueError):
        files.write(out, overwrite=True)
    assert fab.view() is fab.view


def test_save_failure_preserves_existing_files(pcb, tmp_path, monkeypatch):
    files = pcb.fab(stem="lot").to_layer_svgs(layers=["TOP", "BOTTOM"])
    out = tmp_path / "out"
    out.mkdir()
    for name in files:
        (out / name).write_bytes(b"old")
    replace = os.replace

    def fail_second(a, b):
        if Path(b) == out / "lot_BOTTOM.svg":
            raise OSError("disk failure")
        return replace(a, b)

    monkeypatch.setattr(os, "replace", fail_second)
    with pytest.raises(OSError, match="disk failure"):
        files.write(out, overwrite=True)
    assert {p.name: p.read_bytes() for p in out.iterdir()} == dict.fromkeys(
        files, b"old"
    )


def test_assembly_csv_and_variant(pcb):
    fab = pcb.fab(stem="lot")
    bom = fab.to_bom()["BOM for lot.csv"]
    assert list(csv.reader(bom.text.splitlines()))[1] == ["U1", "1", "", "Offset", ""]
    csvfile = fab.to_pnp(units="mil")["Pick Place for lot.csv"]
    assert list(csv.reader(csvfile.text.splitlines()))[1][2:6] == [
        "-270.0000",
        "665.0000",
        "BottomLayer",
        "90.00",
    ]
    plan = {"name": "bare", "parts": {"U1": {"fit": "dnp"}}}
    bare = pcb.fab(stem="bare", variant=plan)
    plan["parts"]["U1"]["fit"] = "manual"
    assert bare.to_pnp().status == bare.to_bom().status == "empty"
    assert fab.to_pnp().status == "written"
    for bad in (
        "bare",
        {"name": "bare", "parts": {}},
        {"name": "test", "parts": {"U1": {"fit": "smt"}}},
    ):
        with pytest.raises(ValueError):
            pcb.fab(variant=bad)
    ipc = bare.to_ipc2581()["bare.cvg"]
    assert ipc.role == "ipc2581" and read_ipc2581(ipc.data).get("revision") == "B"
    assert ipc.data != fab.to_ipc2581()["lot.cvg"].data


def test_artwork_and_drills(pcb):
    fab = pcb.fab(stem="demo")
    films = fab.to_gerbers(datum="absolute")
    assert films["demo.GTL"].text == fab.gerbers()["TOP"]
    assert films["demo.GM1"].key == "PROFILE"
    x1 = fab.to_gerbers(x2_attributes=False, extensions={"TOP": "gbr"}, profile=False)
    assert "demo.GM1" not in x1
    assert not GerberFile.from_string(x1["demo.gbr"].text).file_attrs
    assert x1["demo.gbr"].text == fab.gerbers(x2=False, origin=fab.view.origin)["TOP"]
    files = fab.to_nc_drill(stem="drill", board_edge_rout=False)
    slot = files["drill-SlotHoles-Plated.TXT"]
    assert slot.plated and slot.role == "slot" and slot.span == ("TOP", "BOTTOM")
    assert len(ExcellonFile.from_string(slot.text).objects) == slot.count > 0


def test_stale_and_bad_requests(pcb, tmp_path):
    for bad in ("../trap", "NUL", "drive:path", "why?"):
        with pytest.raises(ValueError):
            pcb.fab(stem=bad)
    fab = pcb.fab()
    for fn, opts in (
        (fab.view, {"geometry": "guess"}),
        (fab.to_svg, {"layers": ["fake"]}),
        (fab.to_bom, {"foo": 1}),
        (fab.to_pnp, {"units": "inch"}),
        (fab.to_gerbers, {"extensions": {"TOP": "GBL"}}),
        (fab.to_nc_drill, {"offset_nm": [0]}),
    ):
        with pytest.raises(ValueError):
            fn(**opts)
    (tmp_path / "board" / "b.epcb2").write_bytes(b"stale")
    for fn in (fab.view, fab.to_bom, fab.to_svg, fab.to_gerbers, fab.to_nc_drill):
        with pytest.raises(Exception, match="(?i)(stale|changed|modified)"):
            fn()


def test_micro_step(pcb, tmp_path):
    fab = pcb.fab()
    out = tmp_path / "fixture" / "pcb.step"
    stats = fab.to_micro_step(out)
    raw = out.read_bytes()
    assert raw.startswith(b"ISO-10303-21;") and raw.rstrip().endswith(
        b"END-ISO-10303-21;"
    )
    assert stats.schema == "ap242" and stats.byte_length == len(raw)
    assert stats.solid_count > 0 and b"MANIFOLD_SOLID_BREP" in raw
    assert stats.entity_count and b"NEXT_ASSEMBLY_USAGE_OCCURRENCE" in raw
    with pytest.raises(ValueError):
        fab.to_micro_step(tmp_path / "board" / "b.epcb2")


def test_output_diagnostics_and_partition(tmp_path):
    from easyeda_powertoys.fab.output import (
        FabDiagnostic,
        FabFile,
        FabOmitted,
        FabOutput,
    )

    d = FabDiagnostic(
        role="board", severity="error", code="missing", message="Missing layer"
    )
    m = FabOmitted("gerber", "test.GTO", "No overlay")
    absent = FabFile(
        "empty.GTO", b"", status="unavailable", diagnostics=(d,), cause="No overlay"
    )
    made = FabFile("report.csv", "é".encode("cp1252"), encoding="cp1252")
    out = FabOutput([absent, made], omitted=[m])
    assert out.omitted == (m,) and out.diagnostics == (d,) and out.status == "partial"
    assert made.text == "é"
    assert out.write(tmp_path) == (tmp_path / "report.csv",)
    assert not (tmp_path / "empty.GTO").exists()
    assert FabOutput([]).status == "empty"
    for invalid in ("../bad", "A/B", "A\\B", "nul", "COM1.gbr", "a."):
        with pytest.raises(ValueError):
            FabOutput([FabFile(invalid, b"")])
    with pytest.raises(ValueError):
        FabOutput([made, FabFile("REPORT.csv", b"")])


def test_pending_artwork_rejected_then_recovers(pcb, tmp_path):
    from easyeda_powertoys import NetRef, Segment

    fab = pcb.fab()
    pcb.add_object(Segment(10, 10, 11, 11, 0.2, "F.Cu", NetRef(name="D+")))
    with pytest.raises(ValueError, match="pending"):
        fab.to_pnp()
    pcb.discard_geometry()
    assert fab.to_pnp().status == "written"
    prior = tmp_path / "prior.step"
    prior.write_bytes(b"saved")
    with pytest.raises(ValueError):
        fab.to_micro_step(prior, {"schema": "malformed"})
    assert prior.read_bytes() == b"saved"
    stats = fab.to_micro_step(
        prior,
        {"schema": "ap214", "drill_mode": "cut", "fuse": True, "layer_key": "F.Cu"},
    )
    assert stats.schema == "ap214" and b"AUTOMOTIVE_DESIGN" in prior.read_bytes()


def test_gerber_coordinates_and_xml_time(pcb):
    fab = pcb.fab(stem="one")
    date = "2026-05-01T04:00:00+02:00"
    kwargs = {
        "offset_nm": (1000000, -2000000),
        "creation_date": date,
        "same_coordinates": "run123",
    }
    text = fab.to_gerbers(**kwargs)["one.GTL"].text
    assert "%TF.SameCoordinates,run123*%" in text and "2026-05-01T02:00:00Z" in text
    x, y = fab.view.origin
    expected = fab.gerbers(origin=(x - 1, y - 2))["TOP"]
    assert [s for s in text.splitlines() if s.startswith("X")] == [
        s for s in expected.splitlines() if s.startswith("X")
    ]
    root = read_ipc2581(
        fab.to_ipc2581(stem="alternate", creation_date=date)["alternate.cvg"].data
    )
    assert root.find("{*}HistoryRecord").get("origination") == "2026-05-01T02:00:00Z"
    assert (
        root.find(".//{*}Step").get("name")
        == root.find(".//{*}StepRef").get("name")
        == "alternate"
    )


def test_invalid_input_does_not_omit_drills_or_corrupt_outputs(pcb, tmp_path):
    fab = pcb.fab(stem="one")
    for fn, opts in (
        (fab.to_gerbers, {"extensions": []}),
        (fab.to_svg, {"layer_colours": []}),
        (fab.to_svg, {"layer_colours": {"top": "bad"}}),
        (fab.to_nc_drill, {"decimal_digits": True}),
        (fab.to_gerbers, {"same_coordinates": "bad%*"}),
    ):
        with pytest.raises(ValueError):
            fn(**opts)
    with pytest.raises(ValueError):
        fab.to_nc_drill().write(tmp_path / "board" / "new", overwrite=True)
    assert not (tmp_path / "board" / "new").exists()
    assert fab.to_nc_drill().omitted[0].files == "one-BoardEdgeRout.TXT"


def test_registered_assembly_plan(pcb, tmp_path):
    import shutil

    from easyeda_powertoys.fab import (
        BakeVirtualLayersOptions,
        Fab,
        FabFile,
        FabOmitted,
        FabOutput,
    )

    assert BakeVirtualLayersOptions().layers
    plan = {"name": "bare", "parts": {"U1": {"fit": "dnp"}}}
    with pytest.raises(ValueError):
        pcb.set_assembly_plan({"name": "bare", "parts": {}})
    with pytest.raises(ValueError):
        pcb.fab(variant="bare")
    pcb.set_assembly_plan(plan)
    plan["parts"]["U1"]["fit"] = "manual"
    with pytest.raises(ValueError, match="pending"):
        pcb.fab(variant="bare")
    folder = shutil.copytree(pcb.design.project_path.parent, tmp_path / "planned")
    for name, data in pcb.design.updates().items():
        (folder / name).write_bytes(data)
    saved = EasyEDAPcb(folder / pcb.design.project_path.name)
    loaded = saved.assembly_plan("bare")
    assert loaded["parts"]["U1"]["fit"] == "dnp"
    loaded["parts"].clear()
    result = saved.fab(variant="bare")
    assert isinstance(result, Fab)
    parts = result.to_bom()
    assert isinstance(parts, FabOutput) and parts.status == "empty"
    assert all(isinstance(o, FabOmitted) for o in parts.omitted)
    assert isinstance(next(iter(saved.fab().to_bom().values())), FabFile)
    with pytest.raises(ValueError):
        saved.bake_virtual_layers(variant="missing")
