"""Exercise manufacturing artwork independently of any desktop installation."""

from xml.etree.ElementTree import fromstring

import pytest
from easyeda_powertoys.fab import FabView
from easyeda_powertoys.fab.paths import bounds
from easyeda_powertoys.fab.svg import write_svg_board
from easyeda_powertoys.fab.text import strokes


@pytest.mark.parametrize(
    ("angle", "extent"),
    [(180, (40, -230, 100, -200)), (90, (100, -260, 130, -200))],
)
def test_native_rectangle_rotates_about_top_left(angle, extent):
    from easyeda_powertoys.design import path_points
    from easyeda_powertoys.fab.paths import native_path
    from shapely import Polygon

    raw = ["R", 100, 200, 60, 30, angle, 0]
    expected = tuple(v * 0.0254 for v in extent)
    assert bounds([native_path(raw)]) == pytest.approx(expected)
    assert Polygon(path_points(raw)).bounds == pytest.approx(expected)


def test_mirrored_rotated_rectangle_keeps_corner_arcs():
    from easyeda_powertoys.fab.paths import Pose, native_path

    path = native_path(["R", 1, 2, 6, 3, 90, 1], Pose(0, 0, 90, True), scale=10)
    assert bounds([path]) == pytest.approx((0.508, -1.016, 2.032, -0.254))
    assert path[0][:2] == path[-1][:2]
    assert [p.angle for p in path if p.angle] == [-90] * 4
    with pytest.raises(ValueError):
        native_path(["R", 1, 2, 6, 3, float("nan"), 0])


def artwork():
    pcb = {("LAYER", f'["LAYER",{i}]'): {"use": True} for i in range(1, 12)}
    pcb["CANVAS", "CANVAS"] = {"originX": 10, "originY": -10}
    pcb["POLY", "edge"] = {
        "layerId": 11,
        "width": 1,
        "path": [
            0,
            0,
            "L",
            100,
            0,
            100,
            -100,
            60,
            -100,
            60,
            -80,
            40,
            -80,
            40,
            -100,
            0,
            -100,
            0,
            0,
        ],
    }
    pcb["POLY", "hole"] = {"layerId": 11, "width": 1, "path": ["CIRCLE", 20, -20, 5]}
    pcb["COMPONENT", "a"] = {"layerId": 2, "x": 40, "y": -50, "angle": 90}
    for k, v in (("Designator", "J1"), ("Footprint", "F")):
        pcb["ATTR", k] = {"parentId": "a", "key": k, "value": v}
    pcb["PAD_NET", '["PAD_NET","a","P","p"]'] = {"padNet": "V&<"}
    pcb["ARC", "arc"] = {
        "layerId": 1,
        "startX": 10,
        "startY": -60,
        "endX": 20,
        "endY": -60,
        "angle": -180,
        "width": 2,
    }
    pcb["STRING", "s"] = {
        "layerId": 4,
        "text": "R7",
        "angle": 90,
        "origin": "CENTER_MIDDLE",
        "fontFamily": "default",
        "fontSize": 12,
        "mirror": True,
        "italic": False,
        "bold": False,
        "strokeWidth": 2,
        "x": 30,
        "y": -30,
    }
    pad = {
        "layerId": 12,
        "centerX": 10,
        "centerY": 5,
        "padAngle": 0,
        "num": "P",
        "plated": False,
        "hole": {"holeType": "SLOT", "width": 10, "height": 4},
        "specialPad": [],
        "defaultPad": {"padType": "RECT", "width": 15, "height": 8},
        "topSolderExpansion": 1,
        "bottomSolderExpansion": 0,
    }
    return pcb, {"F": {("PAD", "p"): pad}}


def test_plated_state_does_not_remove_predrill_mechanical_flash():
    view = FabView.from_records(*artwork())
    (slot,) = view.layers["SLOTS"]
    assert slot.plated is False
    assert bounds(slot.paths) == pytest.approx(
        [43 * 0.0254, 35 * 0.0254, 47 * 0.0254, 45 * 0.0254]
    )
    assert len(view.layers["BOTTOM"]) == 1
    assert view.layers["BOTTOM"][0].net == "V&<"
    assert len(view.layers["BOARD_CUTOUTS"]) == 1
    svg = write_svg_board(
        view,
        ["TOP", "BOTTOM", "BOT_SILK", "SOLDERMASK_FILM_TOP", "SLOTS"],
        mirror=True,
        frame_mm=(0, 0, 2, 2),
        styles={"TOP": {"color": "#123456"}},
    )
    root = fromstring(svg)
    assert root.attrib["viewBox"] == "-0.254 -0.254 2 2"
    assert root.attrib["data-origin-nm"] == "254000 -254000"
    assert "matrix(-1 0 0 1 1.492 0)" in svg
    assert "A 0.127 0.127 0 0 1" in svg
    assert "L 1.27 1.778" in svg
    assert (
        'data-polarity="negative"' in svg and 'mask="url(#SOLDERMASK_FILM_TOP)"' in svg
    )
    assert 'mask="url(#holes)"' in svg and 'clip-path="url(#profile)"' in svg
    assert 'data-net="V&amp;&lt;"' in svg and "#123456" in svg


def test_font_alignment_missing_glyph_and_missing_layer():
    a = strokes("R7", "LEFT_MIDDLE", 10)
    assert a != strokes("R7", "LEFT_MIDDLE", 10, family="Newstroke Mono")
    assert a[0][0].x == -strokes("R7", "LEFT_MIDDLE", 10, mirror=True)[0][0].x
    pcb, libs = artwork()
    pcb["STRING", "s"]["fontFamily"] = "unknown"
    view = FabView.from_records(pcb, libs)
    assert view.diagnostics == ["s: Missing font unknown"]
    with pytest.raises(ValueError):
        write_svg_board(view, ["INNER_16"])
    with pytest.raises(ValueError):
        write_svg_board(
            view, ["TOP"], styles={"TOP": {"color": "url(http://example.org)"}}
        )
    with pytest.raises(ValueError):
        strokes("🧪", "LEFT_TOP", 1)
    pcb["POLY", "edge"]["path"][-1] = 1
    with pytest.raises(ValueError):
        FabView.from_records(pcb, libs)


def test_saved_pour_preserves_internal_clearance_and_fineness():
    pcb, libs = artwork()
    pcb["POUR", "zone"] = {"layerId": 1, "netName": "A", "pourType": {"fineness": 3}}
    view = FabView.from_records(pcb, libs)
    assert view.diagnostics == ["zone: missing saved fill"]
    assert all(i.kind != "pour" for i in view.layers["TOP"])
    pcb["POURED", '["POURED","zone"]'] = {
        "pourFill": [
            {
                "strokeWidth": 0,
                "fill": True,
                "path": [["R", 1, -1, 5, 3, 0, 0], ["CIRCLE", 2, -2, 0.5]],
            }
        ]
    }
    view = FabView.from_records(pcb, libs)
    (pour,) = [i for i in view.layers["TOP"] if i.kind == "pour"]
    assert len(pour.paths) == 2
    assert pour.width == pytest.approx(0.0762)
    assert bounds(pour.paths) == pytest.approx((0.254, 0.254, 1.524, 1.016))


def test_missing_optional_bold_uses_plain_strokes():
    pcb, libs = artwork()
    plain = FabView.from_records(pcb, libs)
    del pcb["STRING", "s"]["bold"]
    assert FabView.from_records(pcb, libs) == plain
    pcb["STRING", "s"]["bold"] = True
    assert FabView.from_records(pcb, libs) != plain


def test_diagnostic_zero_fineness_never_invents_copper():
    pcb, libs = artwork()
    pcb["POUR", "z"] = {"layerId": 1, "netName": "A", "pourType": {"fineness": 0}}
    pcb["POURED", '["POURED","z"]'] = {
        "pourFill": [
            {"strokeWidth": 0, "fill": True, "path": [["R", 1, -1, 5, 3, 0, 0]]}
        ]
    }
    with pytest.raises(ValueError, match="Invalid fill z"):
        FabView.from_records(pcb, libs)
    view = FabView.from_records(pcb, libs, diagnostic=True)
    assert view.diagnostics == ["z: zero fineness, omitted saved fill"]
    assert all(i.kind != "pour" for i in view.layers["TOP"])
