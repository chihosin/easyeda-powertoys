"""SVG fragments in board millimetres, checked at source and placement scope."""

from pathlib import Path
from runpy import run_path
from xml.etree import ElementTree as ET

import easyeda_powertoys as sdk
import pytest
from easyeda_powertoys.pad import PadCustomPrimitive, PadShape, PadType
from easyeda_powertoys.pcb_objects import FilledPolygon

design = run_path(str(Path(__file__).parents[1] / "pose/test_sdk10_pose.py"))["design"]


def test_graphical_contours_and_xml_attributes():
    line = sdk.GrLine(0, 0, 1, 0, stroke=sdk.Stroke(0.2))
    fragment = line.to_svg(
        0.005, fill="red", stroke="blue", stroke_width=0.05, data_key='R & "S"'
    )
    assert isinstance(fragment, str)
    node = ET.fromstring(fragment)
    assert node.get("fill-rule") == "evenodd" and node.get("data-key") == 'R & "S"'
    assert node.get("d").startswith("M 1,-0.1 L 1.038268,-0.092388")
    assert node.get("stroke-width") == "0.05"
    arc = sdk.GrArc(0, 0, 0.5, 1, 1, 0, stroke=sdk.Stroke(0.2))
    assert ET.fromstring(arc.to_svg()).get("d").startswith("M -0.08,-0.06")
    assert len(arc.to_svg(error=0.001)) > len(arc.to_svg())
    assert sdk.GrLine(0, 0, 1, 1).to_svg() == ""
    assert sdk.GrArc(1, 0, 0, 1, -1, 0).to_svg() == ""


def test_route_visibility_offset_and_saved_fill_only():
    ctx = sdk.SvgRenderContext(
        layers=["F.Cu"], precision=2, stroke="green", fill="blue"
    ).with_offset(2, 3)
    line = sdk.Segment(1, 0, 1, 4, 0.3, "F.Cu")
    assert line.to_svg(ctx) == [
        '<path d="M3.00 3.00 L3.00 7.00" style="fill:none; stroke:green; stroke-width:0.30; stroke-linecap:round; stroke-linejoin:round;" />'
    ]
    assert sdk.Arc(1, 0, 1, 2, 1, 4, 0.3, "F.Cu").to_svg(ctx) == line.to_svg(ctx)
    assert sdk.Arc(1, 0, 0, 1, -1, 0, 0.3, "B.Cu").to_svg(ctx) == []
    arc = ET.fromstring(sdk.Arc(1, 0, 0, 1, -1, 0, 0.3, "F.Cu").to_svg(ctx)[0])
    assert arc.get("d") == "M1.00 3.00 A1.00 1.00 0 0 0 3.00 3.00"
    assert sdk.Via(0, 0, 0.6, 0.3, ["B.Cu"]).to_svg(ctx) == []
    via = sdk.Via(0, 0, 0.6, 0.3, ["B.Cu", "F.Cu"])
    assert ET.fromstring(via.to_svg(ctx)[0]).get("r") == "0.30"
    zone = sdk.Zone(layers=["F.Cu"])
    assert zone.to_svg() == []
    zone.filled_polygons.append(FilledPolygon("F.Cu", points=[(0, 0), (1, 1), (0, 1)]))
    assert (
        ET.fromstring(zone.to_svg(ctx)[0]).get("d")
        == "M2.00 3.00 L3.00 4.00 L2.00 4.00 Z"
    )


def test_pad_shapes_and_local_footprint_offsets():
    ctx = sdk.SvgRenderContext(layers=["F.Cu"])
    pad = sdk.Pad("1", PadType.SMD, PadShape.RECT, 2, 1, 90, 2, 1, layers=["*.Cu"])
    fp = sdk.Footprint(
        "test",
        at_x=10,
        at_y=5,
        pads=[pad],
        fp_lines=[sdk.FpLine(1, 2, 3, 4, stroke=sdk.Stroke(0.1))],
    )
    assert len(fp.to_svg()) == 2 and len(fp.to_svg(ctx)) == 1
    assert ET.fromstring(fp.to_svg(ctx)[0]).get("d").split() == [
        "M",
        "12.5000,7.0000",
        "11.5000,7.0000",
        "11.5000,5.0000",
        "12.5000,5.0000",
        "Z",
    ]
    assert not pad.to_svg(sdk.SvgRenderContext(layers=["F.SilkS"]))
    pad.shape = PadShape.CUSTOM
    pad.custom_primitives = [PadCustomPrimitive("gr_arc")]
    with pytest.raises(ValueError, match="custom pad"):
        pad.to_svg()


def test_saved_footprint_rotation_preserves_physical_centers(design):
    board = design.pcb
    fp = board.footprints[0]
    board.authorize(nets={"n"}, movable={"U1"})
    board.relocate("U1", (10, 20, 90))
    (element,) = fp.to_svg(sdk.SvgRenderContext(layers=["F.Cu"], precision=6))
    coords = ET.fromstring(element).get("d").split()[1:-1]
    xy = [tuple(map(float, part.split(","))) for part in coords]
    assert tuple(
        sum(axis) / len(axis) for axis in zip(*xy, strict=True)
    ) == pytest.approx(fp.pads[0].center, abs=1e-6)
    (line,) = fp.to_svg(sdk.SvgRenderContext(layers=["F.SilkS"]))
    assert ET.fromstring(line).get("d").startswith("M9.2380 19.7460")


@pytest.mark.parametrize("sign", [1, -1])
def test_arc_end_caps_join_without_crossing(sign):
    import re

    from shapely import Polygon

    arc = sdk.GrArc(0, 0, 1, sign, 2, 0, stroke=sdk.Stroke(0.2))
    d = ET.fromstring(arc.to_svg(error=0.001)).get("d")
    pts = [(float(x), float(y)) for x, y in re.findall(r"([-0-9.]+),([-0-9.]+)", d)]
    polygon = Polygon(pts)
    assert polygon.is_valid
    assert polygon.bounds == pytest.approx(
        (-0.1, min(0, sign) - 0.1, 2.1, max(0, sign) + 0.1), abs=0.001
    )
