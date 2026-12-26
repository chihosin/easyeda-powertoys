"""Pad local coordinates, board placement and drilled shapes."""

from pathlib import Path
from runpy import run_path

import pytest
from easyeda_powertoys import EasyEDAPcb

_fixture = run_path(str(Path(__file__).parents[1] / "test_pcb.py"))


def test_pad_constructor_and_bounds():
    from easyeda_powertoys import Pad, PadShape, PadType

    pad = Pad("A", PadType.SMD, PadShape.RECT, 4, -5, 90, 8, 2)
    assert pad.shape.value == "rect" and pad.pad_type.value == "smd"
    assert pad.get_bounds().center == pytest.approx((4, -5))
    assert pad.get_bounds().width == pytest.approx(2)
    assert pad.get_bounds().height == pytest.approx(8)
    assert not pad.net and not pad.layers and pad.drill is None
    pad.layers.append("F.Cu")
    pad.shape = PadShape.OVAL
    assert pad.get_bounds().width == pad.get_bounds().height == 8
    other = Pad("", PadType.NP_THRU_HOLE, PadShape.CIRCLE, 0, 0, size_x=3)
    assert other.layers == [] and other.get_bounds().height == 3
    with pytest.raises(ValueError):
        other.land(1)


def test_bottom_slot_and_same_number(tmp_path):
    path = _fixture["board"](tmp_path / "src").manifest
    pcb = EasyEDAPcb(path)
    (fp,) = pcb.footprints
    a, b = fp.pads
    assert a.number == b.number == "A"
    assert (a.local_id, b.local_id) == ("p1", "p2")
    assert a.source.record_id == a.local_id and a.source.instance_path == fp.uuid
    assert a.source.document_uuid == "F"
    assert pcb.resolve_net_name(a.net) == "D+"
    assert a.pad_type.value == "thru_hole" and a.plated
    assert a.layer_ids == (1, 2) and a.layers == ["*.Cu", "*.Mask"]
    assert (a.at_x, a.at_y, a.at_angle) == pytest.approx((-0.254, 0.762, 90))
    assert a.center == pytest.approx((-0.508, -1.778))
    assert (a.size_x, a.size_y) == pytest.approx((0.254, 0.3048))
    assert a.drill_oval
    assert (a.drill, a.drill_width, a.drill_height) == pytest.approx(
        (0.1016, 0.1016, 0.254)
    )
    assert a.hole.bounds == pytest.approx((-0.635, -1.8288, -0.381, -1.7272))
    assert a.land(2).bounds == pytest.approx((-0.6604, -1.905, -0.3556, -1.651))
    assert a.board_bounds.center == pytest.approx(a.center)
    assert a.opening_on(1).equals(a.copper)
    with pytest.raises(ValueError):
        a.land(15)


def test_bottom_local_angle_and_slot_offset(tmp_path):
    path = _fixture["board"](tmp_path / "src").manifest
    board = path.parent / "b.epcb2"
    board.write_text(
        board.read_text()
        .replace('"padAngle":0', '"padAngle":30')
        .replace('"relativeAngle":0', '"relativeAngle":90')
        .replace('"padOffsetX":0', '"padOffsetX":1')
        .replace('"padOffsetY":0', '"padOffsetY":2')
    )
    pad = EasyEDAPcb(path).footprints[0].pads[0]
    assert pad.at_angle == 60
    assert pad.center == pytest.approx((-0.508, -1.778))
    assert pad.drill_oval and (pad.drill_width, pad.drill_height) == pytest.approx(
        (0.254, 0.1016)
    )
    assert (pad.hole.centroid.x, pad.hole.centroid.y) == pytest.approx(
        (-0.4572, -1.8034)
    )
    assert (pad.drill_offset_x, pad.drill_offset_y) == pytest.approx((0.0254, 0.0508))


def test_conservative_oval_differs_from_ellipse_and_roundrect(tmp_path):
    import json

    path = _fixture["board"](tmp_path / "src").manifest
    board = path.parent / "b.epcb2"
    rows = []
    for line in board.read_text().splitlines():
        head, body = line[:-1].split("||", 1)
        if json.loads(head)["type"] == "PAD":
            b = json.loads(body)
            spec = b["defaultPad"]
            if json.loads(head)["id"] == "p1":
                spec["radius"] = 40
            else:
                spec["padType"] = "ELLIPSE"
            b.update(
                hole=None, layerId=1, topPasteExpansion=-10, bottomPasteExpansion=0
            )
            body = json.dumps(b)
        rows.append(head + "||" + body + "|")
    board.write_text("\n".join(rows) + "\n")
    roundrect, ellipse = EasyEDAPcb(path).footprints[0].pads
    assert (
        roundrect.shape.value == "roundrect"
        and roundrect.native_radius == 40
        and roundrect.roundrect_rratio == pytest.approx(0.2)
    )
    assert ellipse.shape.value == "custom" and ellipse.native_shape == "ELLIPSE"
    assert ellipse.layer_ids == (2,) and ellipse.layers == ["B.Cu", "B.Mask"]
    assert ellipse.pad_type.value == "smd" and ellipse.drill is None
    assert ellipse.board_bounds.width == pytest.approx(0.3048)
    assert ellipse.board_bounds.height == pytest.approx(0.254)
    import math

    assert ellipse.land(2).area == pytest.approx(math.pi * 0.127 * 0.1524, rel=0.0002)
    assert roundrect.land(2).area == pytest.approx(
        0.254 * 0.3048 - (4 - math.pi) * 0.0508**2, rel=0.0002
    )


def test_bottom_disabled_mask_preserves_opposite_face(tmp_path):
    path = _fixture["board"](tmp_path / "src").manifest
    board = path.parent / "b.epcb2"
    board.write_text(
        board.read_text().replace('"topSolderExpansion":0', '"topSolderExpansion":-10')
    )
    a = EasyEDAPcb(path).footprints[0].pads[0]
    assert a.layers == ["*.Cu", "F.Mask"]
    assert a.opening_on(2).is_empty and not a.opening_on(1).is_empty


def test_standalone_npth_does_not_need_owner(tmp_path):
    standalone = _fixture["row"](
        "PAD",
        "loose",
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
    )
    path = _fixture["board"](tmp_path / "src", standalone).manifest
    (pad,) = EasyEDAPcb(path).standalone_pads
    assert pad.local_id == "loose" and not pad.number and not pad.plated
    assert pad.source.instance_path is None and pad.source.document_uuid == "P"
    assert pad.pad_type.value == "np_thru_hole" and pad.center == pytest.approx(
        (0.127, 0.254)
    )
    assert pad.board_bounds.width == pytest.approx(0.508)
