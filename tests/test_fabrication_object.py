from xml.etree.ElementTree import fromstring

import pytest
from easyeda_powertoys import EasyEDADesign, NetRef, Segment
from test_pcb import board, row


def design(tmp_path, *extra):
    p = board(
        tmp_path / "sample",
        row(
            "LAYER",
            (11,),
            layerType="BOARD_OUTLINE",
            layerName="Board Outline",
            use=True,
            locked=False,
        ),
        row(
            "POLY",
            "board",
            layerId=11,
            width=1,
            path=[-500, 500, "L", 500, 500, 500, -500, -500, -500, -500, 500],
        ),
        *extra,
    )
    raw = p.manifest.parent / "b.epcb2"
    raw.write_bytes(
        raw.read_bytes().replace(
            b'"valueVisible":true',
            b'"valueVisible":true,"origin":"LEFT_MIDDLE","fontFamily":"default","italic":false,"bold":false,"fontSize":25,"strokeWidth":4',
        )
    )
    return EasyEDADesign.from_file(p.manifest)


def test_fabrication_saved_selection_and_staleness(tmp_path):
    d = design(tmp_path)
    from easyeda_powertoys import Fabrication, FabView

    b = d.pcb
    for source in (d.project, d, b):
        assert (
            FabView.from_project(source).layers
            == FabView.from_project(d.project.source).layers
        )
    fab = b.fabrication()
    assert isinstance(fab, Fabrication)
    assert b.fab_view().layers == fab.view.layers
    assert fromstring(fab.svg(["TOP"], mirror=True)).get("data-layer") == "Board"
    assert set(fab.excellon()) == {"PTH"}
    assert "%TF.FileFunction,Copper,L1,Top*%" in fab.gerbers(["TOP"])["TOP"]
    for keys in (["TOP", "TOP"], ["UNKNOWN"], []):
        with pytest.raises(ValueError):
            fab.gerbers(keys)
    with pytest.raises(ValueError):
        FabView.from_project(b, "wrong")
    b.add_object(Segment(10, 10, 11, 11, 0.2, "F.Cu", NetRef(name="D+")))
    with pytest.raises(ValueError, match="pending"):
        b.fab_view()
    with pytest.raises(ValueError, match="pending"):
        fab.excellon()
    b.discard_geometry()
    assert fab.excellon()
    (d.project_path.parent / "unexpected").touch()
    with pytest.raises(ValueError, match="Changed project"):
        fab.svg(["TOP"])


def test_stale_fill_is_a_diagnostic_only(tmp_path):
    d = design(tmp_path, row("POUR", "test", layerId=1, netName="D+"))
    with pytest.raises(ValueError, match="missing saved fill"):
        d.pcb.fabrication()
    fab = d.pcb.fabrication(diagnostic=True)
    assert any("missing saved fill" in s for s in fab.view.diagnostics)
    with pytest.raises(ValueError, match="missing saved fill"):
        fab.gerbers()


def test_native_export_refuses_stale_source_before_client(tmp_path):
    d = design(tmp_path)
    fab = d.pcb.fabrication()
    (d.project_path.parent / "changed").touch()
    out = tmp_path / "films"
    with pytest.raises(ValueError, match="Changed project"):
        fab.export_native(None, against=tmp_path / "check.json", out=out)
    assert not out.exists()
