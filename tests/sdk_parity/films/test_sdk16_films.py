"""Read back asymmetric, metric and multi-layer artwork from the PCB entry point."""

from pathlib import Path
from runpy import run_path
from xml.etree import ElementTree as ET

import pytest
from easyeda_powertoys import EasyEDAPcb
from easyeda_powertoys.artwork import gerber_geometry
from gerbonara import ExcellonFile, GerberFile
from gerbonara.utils import MM
from shapely import Point

_row = run_path(str(Path(__file__).parents[2] / "test_pcb.py"))["row"]
_project = run_path(str(Path(__file__).parents[1] / "test_sdk06_copper.py"))["project"]


@pytest.fixture
def pcb(tmp_path):
    path = _project(tmp_path)
    records = [
        _row("LAYER", (i,), layerType=kind, use=True)
        for i, kind in [
            (1, "TOP"),
            (15, "SIGNAL"),
            (16, "PLANE"),
            (2, "BOTTOM"),
            (5, "MASK"),
            (11, "OUTLINE"),
        ]
    ]
    records += [
        _row("CANVAS", "CANVAS", originX=100, originY=50, unit="mm"),
        _row(
            "POLY",
            "edge",
            layerId=11,
            width=3,
            path=[0, 0, "L", 1000, 0, 1000, 1000, 0, 1000, 0, 0],
        ),
        _row(
            "VIA",
            "via",
            centerX=250,
            centerY=300,
            viaType="NORMAL",
            viaDiameter=20,
            holeDiameter=8,
            netName="GND",
            topSolderExpansion=0,
        ),
        _row(
            "ARC",
            "arc",
            layerId=16,
            netName="GND",
            startX=100,
            startY=100,
            endX=300,
            endY=100,
            angle=180,
            width=10,
        ),
        _row(
            "FILL",
            "cut",
            layerId=12,
            fillStyle="SOLID",
            width=0,
            path=[["CIRCLE", 700, 400, 10]],
        ),
    ]
    with (tmp_path / "x.epcb2").open("a") as f:
        f.writelines(records)
    return EasyEDAPcb(path)


def test_gerbers_use_physical_order_and_preserve_clearance(pcb):
    result = pcb.fabrication().gerbers()
    films = {k: GerberFile.from_string(v) for k, v in result.items()}
    assert set(films) == {
        "TOP",
        "INNER_15",
        "INNER_16",
        "BOTTOM",
        "TOP_SOLDER_MASK",
        "BOARD_OUTLINE",
    }
    for index, (key, side) in enumerate(
        [("TOP", "Top"), ("INNER_15", "Inr"), ("INNER_16", "Inr"), ("BOTTOM", "Bot")], 1
    ):
        film = films[key]
        assert film.import_settings.unit == MM
        assert film.file_attrs[".FileFunction"] == ("Copper", f"L{index}", side)
        assert film.file_attrs[".FilePolarity"] == ("Positive",)
        assert gerber_geometry(film).contains(Point(6.35, -7.62))
    assert films["TOP_SOLDER_MASK"].file_attrs[".FilePolarity"] == ("Negative",)
    assert gerber_geometry(films["TOP"]).contains(Point(2, -2))
    assert not gerber_geometry(films["TOP"]).contains(Point(12, -12))
    assert gerber_geometry(films["INNER_16"]).contains(Point(5.08, 0))
    assert not gerber_geometry(films["INNER_15"]).contains(Point(5.08, 0))


def test_excellon_plating_and_coordinates_are_not_svg_relative(pcb):
    data = pcb.fabrication().excellon()
    assert set(data) == {"PTH", "NPTH"}
    for role, expected in [
        ("PTH", (6.35, 7.62, 0.2032)),
        ("NPTH", (17.78, 10.16, 0.508)),
    ]:
        file = ExcellonFile.from_string(data[role])
        assert file.import_settings.unit == MM
        (hole,) = file.objects
        assert hole.aperture.plated is (role == "PTH")
        assert (hole.x, hole.y, hole.aperture.diameter) == pytest.approx(expected)


def test_svg_reflects_once_about_the_frame_after_origin_shift(pcb):
    fab = pcb.fabrication()
    normal, mirrored = [
        ET.fromstring(fab.svg(["BOTTOM"], mirror=m)) for m in (False, True)
    ]
    assert normal.attrib == mirrored.attrib
    assert list(map(float, normal.get("viewBox").split())) == pytest.approx(
        (-2.54, -24.13, 25.4, 25.4)
    )
    assert normal.findall(".//*[@transform]") == []
    (group,) = mirrored.findall(".//*[@transform]")
    assert group.get("transform") == "matrix(-1 0 0 1 20.32 0)"
    query = ".//*[@data-key='BOTTOM']"
    assert (
        ET.tostring(normal.find(query)).strip()
        == ET.tostring(group.find(query)).strip()
    )
    assert group.find(query).get("mask") == "url(#holes)"


def test_missing_fill_stays_diagnostic_instead_of_becoming_partial_artwork(
    pcb, tmp_path
):
    path = tmp_path / "x.epcb2"
    lines = path.read_text().splitlines(keepends=True)
    path.write_text("".join(line for line in lines if '"type":"POURED"' not in line))
    incomplete = EasyEDAPcb(tmp_path / "p.eprj3")
    with pytest.raises(ValueError, match="missing saved fill"):
        incomplete.fab_view()
    diagnostic = incomplete.fabrication(diagnostic=True)
    assert any("z: missing saved fill" in item for item in diagnostic.view.diagnostics)
    with pytest.raises(ValueError, match="missing saved fill"):
        diagnostic.gerbers()
