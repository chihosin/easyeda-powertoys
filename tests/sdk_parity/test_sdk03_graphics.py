"""Observable board graphics in document mm, with positive Y down."""

from pathlib import Path

import pytest
from easyeda_powertoys.easyeda_design import SourceLocation
from easyeda_powertoys.eprj3 import Atom
from easyeda_powertoys.pcb_graphics import (
    BoundingBox,
    FillType,
    GrArc,
    GrCircle,
    GrLine,
    GrPoly,
    GrRect,
    GrText,
    Stroke,
    arc_midpoint,
    graphics,
)

SOURCE = SourceLocation(Path("board.epcb2"), 5, "board", "pcb", "version", "e5")


def draw(kind, layer="Edge.Cuts", **body):
    atom = Atom("board.epcb2", "pcb", 5, {"type": kind, "id": "e5"}, body)
    return list(graphics(atom, layer, SOURCE))


def test_bounds_mutation_and_union():
    box = BoundingBox()
    assert box.is_empty and not box.is_valid()
    assert box.width == box.height == 0
    assert box.expand((3, 2)) is None
    assert box.merge(BoundingBox.from_points([(1, 2), (2, 6)])) is None
    assert box.center == box.get_center() == (2, 4)
    assert box.width == box.get_width() == 2
    assert box.height == box.get_height() == 4
    assert box.union(BoundingBox()) == box
    assert box.expand_by_xy(1, 2) == BoundingBox(0, 0, 4, 8)
    assert box.expand_by(1) == BoundingBox(0, 1, 4, 7)
    assert box == BoundingBox(1, 2, 3, 6)


def test_standalone_geometry_and_stroke():
    line = GrLine(1, 2, 3, 4, stroke=Stroke(0.2))
    assert (line.start, line.end, line.width, line.layer) == (
        (1, 2),
        (3, 4),
        0.2,
        "Edge.Cuts",
    )
    assert line.get_bounds() == BoundingBox(0.9, 1.9, 3.1, 4.1)
    assert GrRect(4, 3, 2, 1).get_bounds() == BoundingBox(2, 1, 4, 3)
    assert GrCircle(1, 2, 4, 6).radius == 5
    assert GrPoly([(1, 1), (3, 1), (3, 4)]).get_bounds() == BoundingBox(1, 1, 3, 4)
    assert GrPoly().get_bounds().is_empty
    assert GrArc(1, 0, 2, 0, 3, 0).get_bounds() == BoundingBox(1, 0, 3, 0)


def test_signed_major_arc_extrema_and_margin():
    arc = GrArc(1, 0, -1, 0, 0, 1, stroke=Stroke(0.4))
    assert arc.mid == (-1, 0)
    assert arc.get_bounds().center == pytest.approx((0, 0))
    assert arc.get_bounds().width == pytest.approx(2.4)
    assert arc.get_bounds().height == pytest.approx(2.4)
    assert arc_midpoint((0, 0), (2, 0), 180) == pytest.approx((1, 1))
    assert arc_midpoint((0, 0), (2, 0), -270) == pytest.approx((1, -1 - 2**0.5))
    with pytest.raises(ValueError):
        arc_midpoint((0, 0), (2, 0), 360)


def test_compound_outline_preserves_curves_source_and_lock():
    parts = draw(
        "POLY",
        locked=True,
        width=4,
        path=[0, 0, "L", 100, 0, 100, 100, "ARC", -180, 0, 100],
    )
    assert [type(item) for item in parts] == [GrLine, GrLine, GrArc]
    assert all(
        item.source.path == SOURCE.path
        and item.uuid == SOURCE.record_id
        and item.locked
        for item in parts
    )
    assert [item.source.part_index for item in parts] == [0, 1, 2]
    assert parts[0].width == pytest.approx(0.1016)
    assert parts[1].end == parts[2].start == (2.54, -2.54)
    assert parts[2].mid == pytest.approx((1.27, -1.27))


def test_native_rectangle_circle_and_solid_fill():
    (rect,) = draw("POLY", path=["R", 0, 100, 200, 100, 0, 0])
    assert isinstance(rect, GrRect) and rect.source is SOURCE
    assert rect.get_bounds() == BoundingBox(0, -2.54, 5.08, 0)
    rounded = draw("POLY", path=["R", 0, 100, 200, 100, 0, 10])
    assert [type(p) for p in rounded] == [GrLine, GrArc] * 4
    assert rounded[0].start == rounded[-1].end
    circle, poly = draw(
        "FILL", path=[["CIRCLE", 0, 0, 50], [0, 0, "L", 100, 0, 0, 100, 0, 0]]
    )
    assert (circle.source.part_index, poly.source.part_index) == (0, 1)
    assert isinstance(circle, GrCircle) and circle.radius == 1.27
    assert isinstance(poly, GrPoly) and poly.fill == FillType.SOLID
    assert poly.get_bounds() == BoundingBox(0, -2.54, 2.54, 0)


def test_diagonal_rectangle_preserves_all_four_edges():
    raw = ["R", 500, 200, 60, 30, 45, 0]
    edges = draw("POLY", path=raw)
    assert [type(p) for p in edges] == [GrLine] * 4
    assert edges[0].start == pytest.approx((12.7, -5.08))
    assert edges[0].end == pytest.approx((13.77763, -6.15763), abs=0.000005)
    (fill,) = draw("FILL", path=[raw])
    assert isinstance(fill, GrPoly)
    assert fill.points == [p.start for p in edges] + [edges[-1].end]


def test_non_copper_line_arc_and_mirrored_text():
    coords = {"startX": 100, "startY": 0, "endX": 0, "endY": 100}
    (line,) = draw("LINE", "F.SilkS", **coords)
    (arc,) = draw("ARC", "B.SilkS", **coords, angle=90)
    assert (line.layer, arc.layer) == ("F.SilkS", "B.SilkS")
    assert line.start == arc.start == (2.54, 0)
    assert arc.mid == pytest.approx((2.54 / 2**0.5, -2.54 / 2**0.5))
    (text,) = draw(
        "STRING",
        "B.SilkS",
        text="AB",
        x=0,
        y=0,
        mirror=True,
        origin="LEFT_BOTTOM",
        fontSize=40,
        strokeWidth=4,
    )
    assert isinstance(text, GrText) and text.is_mirrored
    assert text.get_bounds().max_x < 0


def test_standalone_properties_and_bounds_track_edits():
    arc = GrArc(1, 0, 0, 1, -1, 0)
    arc.mid_y = -1
    arc.stroke.width = 0.4
    assert arc.get_bounds().min_y == pytest.approx(-1.2)
    assert arc.get_bounds().max_y == pytest.approx(0.2)
    assert GrLine(1, 2, 3, 4).width == 0


def test_invalid_path_does_not_return_partial_graphics():
    with pytest.raises(ValueError):
        draw("POLY", path=[0, 0, "L", 100, 0, "ARC", 0, 100, 100])
    with pytest.raises(ValueError):
        draw("POLY", path=[0, 0, "ARC", 90, 0, 0])
    with pytest.raises(ValueError):
        draw("FILL", path=[["CIRCLE", 0, 0, 50], ["UNKNOWN", 1, 1]])


def test_filled_path_keeps_curve_extrema():
    (poly,) = draw("FILL", path=[0, 0, "ARC", 180, 100, 0, "L", 0, 0])
    assert poly.get_bounds().max_y == pytest.approx(1.27)


def test_polygon_bounds_follow_points_and_mirror_is_read_only():
    (poly,) = draw("FILL", path=[0, 0, "L", 100, 0, 0, 100, 0, 0])
    poly.points[1] = (5, 0)
    assert poly.get_bounds().max_x == 5
    text = GrText("A", 0, 0)
    with pytest.raises(AttributeError):
        text.is_mirrored = True
