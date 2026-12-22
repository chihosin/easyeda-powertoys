import pytest
from easyeda_powertoys import EasyEDAPcb, Keepout, Zone, ZonePolygon
from test_metadata import board, row


def test_only_custom_properties_without_changing_document_title(tmp_path):
    pcb = EasyEDAPcb.new(property_scope="custom")
    assert list(pcb.properties) == []
    assert not pcb.set_property_value("lot", "b")
    prop = pcb.upsert_property("lot", "a")
    assert pcb.get_property_object("lot") is prop
    assert pcb.set_property_value("lot", "b") and prop.value == "b"
    assert list(pcb.iter_properties()) == [prop]
    assert pcb.remove_property("lot") and not pcb.remove_property("lot")
    assert pcb.design.updates() == {}
    other = pcb.design.fork().pcb
    assert list(other.properties) == []
    assert other.set_property_value("title", "batch/alpha", create=True)
    assert not pcb.properties
    other.upsert_property("description", "")
    other.upsert_property("lot", "A")
    assert set(other.design.updates()) == {other.design.project_path.name}
    files = other.project.write_project(tmp_path / "copy")
    native = EasyEDAPcb(files.project_file)
    assert native.get_property("title") == "PCB1"
    assert native.get_property("lot") == "A"
    saved = EasyEDAPcb.from_file(files.project_file, property_scope="custom")
    assert {p.key: p.value for p in saved.iter_properties()} == {
        "lot": "A",
        "title": "batch/alpha",
        "description": "",
    }
    assert saved.remove_property("title") and saved.get_property("title") is None
    assert saved.get_property("description") == ""
    assert saved.remove_property("description")
    assert set(saved.design.updates()) == {files.project_file.name}


def test_scope_validation():
    assert not EasyEDAPcb(property_scope="custom").properties
    with pytest.raises(ValueError):
        EasyEDAPcb.new(property_scope="unknown")


@pytest.mark.parametrize(
    "body",
    [
        {"originX": 1},
        {"originX": None, "originY": 1},
        {"originX": True, "originY": 1},
        {"originX": 1, "originY": False},
        {"originX": 1, "originY": "0"},
        {"originX": 10**400, "originY": 0},
    ],
)
def test_bad_canvas_is_not_a_coordinate(tmp_path, body):
    pcb = board(tmp_path, row("CANVAS", "CANVAS", **body))
    with pytest.raises(ValueError):
        _ = pcb.grid_origin_mm


def test_origin_absent_zero_and_units(tmp_path):
    assert board(tmp_path).grid_origin_mm is None
    assert EasyEDAPcb.new().grid_origin_mm == (0, 0)
    pcb = board(tmp_path, row("CANVAS", "CANVAS", originX=100, originY=40))
    assert pcb.grid_origin_mm == pcb.aux_axis_origin_mm == (2.54, -1.016)


def test_pcb_reports_same_arc_as_the_object(tmp_path):
    pcb = board(
        tmp_path,
        row(
            "ARC",
            "a",
            startX=0,
            startY=0,
            endX=100,
            endY=0,
            width=10,
            angle=180,
            layerId=1,
        ),
    )
    (arc,) = pcb.arcs
    assert pcb.get_bounds() == pcb.get_bounds(["F.Cu"]) == arc.get_bounds()
    assert pcb.get_bounds(["B.Cu"]).is_empty
    assert pcb.get_bounds([]).is_empty
    assert pcb.physical_bounds() == arc.physical_bounds()


def test_board_bounds_include_standalone_drill(tmp_path):
    pcb = board(
        tmp_path,
        row(
            "PAD",
            "h",
            num="",
            centerX=5,
            centerY=-10,
            layerId=12,
            plated=False,
            netName="",
            hole={"holeType": "ROUND", "width": 20, "height": 20},
            defaultPad={"padType": "ELLIPSE", "width": 20, "height": 20},
            specialPad=[],
            padAngle=0,
            padOffsetX=0,
            padOffsetY=0,
            relativeAngle=0,
        ),
    )
    (pad,) = pcb.standalone_pads
    assert pcb.get_bounds() == pad.board_bounds
    assert pcb.get_bounds(["B.Cu"]) == pad.board_bounds
    assert pcb.get_bounds(["F.SilkS"]).is_empty
    assert pcb.get_bounds(["In9.Cu"]).is_empty
    assert pcb.get_bounds(["F.Mask"]) == pad.board_bounds


def test_locked_keepout_stays_locked(tmp_path):
    pcb = EasyEDAPcb.new()
    area = Zone(
        layers=["F.Cu"],
        name="guard",
        locked=True,
        keepout=Keepout(pads="allowed"),
        polygons=[ZonePolygon([(1, 1), (2, 1), (2, 2)])],
    )
    assert pcb.add_object(area) is area
    with pytest.raises(ValueError):
        pcb.remove_object(area)
    saved = EasyEDAPcb(pcb.project.write_project(tmp_path / "out").project_file)
    assert saved.zones[0].name == "guard"
    assert saved.zones[0].locked
    assert saved.zones[0].keepout == area.keepout


def test_native_cubic_path_and_center_arc_keep_subpath_ownership(tmp_path):
    path = [
        0,
        0,
        "L",
        100,
        0,
        "C",
        100,
        100,
        200,
        100,
        200,
        0,
        200,
        -100,
        300,
        -100,
        300,
        0,
        "CARC",
        180,
        400,
        0,
    ]
    pcb = board(tmp_path, row("POLY", "a", path=path, width=4, layerId=11))
    first, second = pcb.gr_curves
    (line,) = pcb.gr_lines
    (arc,) = pcb.gr_arcs
    assert first.points == [(2.54, 0), (2.54, -2.54), (5.08, -2.54), (5.08, 0)]
    assert line.end == first.p0 and first.p3 == second.p0 and second.p3 == arc.start
    assert first.width == pytest.approx(0.1016)
    assert [item.source.part_index for item in (line, first, second, arc)] == [
        0,
        1,
        2,
        3,
    ]
    assert pcb.by_source(second.source) is second
    assert pcb.get_bounds().min_y == pytest.approx(-1.9558)
    assert len(pcb.board_outline_carriers()) == 4


@pytest.mark.parametrize("kind", ["TEXTBOX", "ELLIPSE", "ELLIPSE_ARC", "BEZIER"])
def test_unsupported_board_graphic_is_locatable(tmp_path, kind):
    pcb = board(tmp_path, row(kind, "missing", layerId=11))
    assert pcb.unknown_elements.first().key[2] == "missing"
    with pytest.raises(ValueError, match=f"{kind}.*missing"):
        pcb.get_bounds()


@pytest.mark.parametrize(
    "tail",
    [
        [1, 2, 3, 4],
        [1, 2, 3, 4, 5, True],
        [1, 2, 3, 4, 5, 6, 7, 8],
    ],
)
def test_partial_bezier_fails_before_exposing_any_segments(tmp_path, tail):
    pcb = board(
        tmp_path, row("POLY", "bad", layerId=11, path=[0, 0, "L", 1, 2, "C", *tail])
    )
    with pytest.raises(ValueError, match="bad"):
        list(pcb.gr_lines)


def test_bottom_footprint_curve_is_mirrored(tmp_path):
    from easyeda_powertoys import FpCurve

    (tmp_path / "lib.epcb2").write_text(
        row("DOCHEAD", "lib", docType="FOOTPRINT", uuid="lib")
        + row("POLY", "c1", layerId=3, path=[0, 0, "C", 0, 100, 100, 100, 100, 0])
    )
    pcb = board(
        tmp_path,
        row("COMPONENT", "c", x=0, y=0, layerId=2),
        row("ATTR", "a", parentId="c", key="Footprint", value="lib"),
    )
    fp = pcb.footprints[0]
    (curve,) = fp.fp_curves
    assert isinstance(curve, FpCurve) and curve.layer == "B.SilkS"
    assert curve.p1 == (0, 2.54)
    assert " C " in "".join(fp.to_svg())


def test_detached_curve_does_not_change_upstream_footprint_bounds():
    from easyeda_powertoys import Footprint, FpCurve

    fp = Footprint("detached")
    fp.add_object(FpCurve([(0, 0), (0, 2), (1, 2), (1, 0)]))
    assert fp.get_bounds().is_empty
