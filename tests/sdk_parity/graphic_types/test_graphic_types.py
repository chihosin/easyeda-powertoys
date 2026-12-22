"""Public footprint graphics, shape bounds and native source ownership."""

from pathlib import Path
from runpy import run_path

import easyeda_powertoys as sdk
import pytest
from easyeda_powertoys.pcb_graphics import FillType, GrLine, GrPoly, GrText, Stroke

design = run_path(str(Path(__file__).parents[1] / "pose/test_sdk10_pose.py"))["design"]


def test_footprint_local_objects_and_bounds():
    line = sdk.FpLine(2, 4, 1, 6, "B.SilkS", Stroke(0.4), "L")
    poly = sdk.FpPoly(
        [(0, 1), (-1, 3), (0, 2)], "F.Fab", Stroke(0.2), FillType.YES, "P"
    )
    text = sdk.FpText("user", "AB", 2, 3, 90, "B.SilkS", False, True, True, "T")
    assert isinstance(line, GrLine) and (line.layer, line.uuid) == ("B.SilkS", "L")
    assert line.get_bounds().width == pytest.approx(1.4)
    assert (
        isinstance(poly, GrPoly)
        and poly.is_filled
        and poly.get_bounds().height == pytest.approx(2.2)
    )
    assert isinstance(text, GrText) and text.hide and text.unlocked and text.uuid == "T"
    assert text.get_bounds().width == pytest.approx(1.27)
    assert text.get_bounds().height == pytest.approx(1.778)
    prop = sdk.Property("Reference", "R1", 5, 6, 90)
    prop.effects.justify = ["mirror", "left", "bottom"]
    prop.effects.font.size_x = 2
    assert prop.is_mirrored and (prop.h_align, prop.v_align) == ("left", "bottom")
    assert prop.get_bounds().height == pytest.approx(2.8)
    fp = sdk.Footprint("standalone")
    for item in (line, poly, text, prop):
        assert fp.add_object(item) is item
    assert fp.objects.first(sdk.FpLine) is line
    assert fp.fp_texts == [text] and fp.fp_polys == [poly]
    assert fp.get_property_object("Reference") is prop


def test_cubic_and_box_behavior():
    pts = [(0, 0), (0, 4), (4, 4), (4, 0)]
    curve = sdk.GrCurve(pts, "Edge.Cuts", Stroke(0.2), "curve", locked=True)
    assert [curve.p0, curve.p1, curve.p2, curve.p3] == pts
    assert curve.locked and curve.width == 0.2
    assert curve.to_polyline(0.5) == [
        (0, 0),
        (0.625, 2.25),
        (2, 3),
        (3.375, 2.25),
        (4, 0),
    ]
    assert curve.get_bounds().max_y == pytest.approx(3.1)
    assert sdk.GrCurve().p0 is None and not sdk.GrCurve().to_polyline()
    fp = sdk.Footprint("standalone")
    child = sdk.FpCurve(pts, "F.SilkS", Stroke(0.2), "child")
    assert fp.add_object(child) is child and fp.fp_curves == [child]
    box = sdk.GrTextBox("X", 3, 5, 1, 2, polygon_points=pts, locked=True)
    assert box.get_bounds().width == pytest.approx(2.12)
    assert box.h_align == "left" and box.v_align == "center" and not box.is_mirrored
    local = sdk.FpTextBox("X", 3, 5, 1, 2, polygon_points=pts, locked=True)
    assert local.get_bounds().width == pytest.approx(4.12)
    assert fp.add_object(local) is local and fp.fp_text_boxes == [local]
    # Upstream Footprint.get_bounds excludes fp_curves.
    assert fp.get_bounds().width == pytest.approx(4.12)


def test_saved_graphics_and_explicit_write_limits(design):
    board = design.pcb
    fp = board.footprints[0]
    line, text = fp.fp_lines[0], fp.fp_texts[0]
    prop = fp.get_property_object("Reference")
    assert type(line) is sdk.FpLine and line.source.record_id == "line"
    assert type(text) is sdk.FpText and text.text_type == "user"
    assert fp.objects.first(sdk.FpText) is text and text.source.record_id == "text"
    assert type(prop) is sdk.Property and prop.effects.font.bold
    assert prop.effects.font.size_y == pytest.approx(0.0254 * 40)
    assert prop.effects.font.face == "JetBrains Mono"
    for item in (sdk.GrCurve(), sdk.GrTextBox("A")):
        with pytest.raises(TypeError, match="unsupported PCB object"):
            board.add_object(item)
    with pytest.raises(TypeError, match="bound footprint"):
        fp.add_object(sdk.FpTextBox("A"))


def test_original_property_style_remains_mutable():
    old = sdk.Property(
        "Field", "V", 1, 2, 0, "F.Fab", False, True, "V1", False, mirror=True
    )
    assert not old.graphical and old.is_mirrored
    old.font_size = 2
    old.mirror = False
    assert old.get_bounds().height == pytest.approx(2)
    assert not old.is_mirrored


def test_unverified_native_path_has_no_fabricated_fallback():
    draw = run_path(str(Path(__file__).parents[1] / "test_sdk03_graphics.py"))["draw"]
    with pytest.raises(ValueError, match="Unsupported native graphic"):
        draw("TEXTBOX", text="A")
    with pytest.raises(ValueError, match="Unsupported path operator"):
        draw("POLY", path=[0, 0, "BEZIER", 1, 2, 3, 4, 5, 6])
