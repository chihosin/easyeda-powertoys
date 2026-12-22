"""Placed children remain live when native components move or flip."""

import pytest
from easyeda_powertoys import EasyEDADesign, Footprint
from easyeda_powertoys.design import Design
from easyeda_powertoys.eprj3 import compact

MIL = 0.0254


@pytest.fixture
def design(tmp_path):
    path = tmp_path / "live.eprj3"
    path.write_text(
        compact(
            {
                "profile": {
                    "boards": {"b": {"uuid": "b", "title": "B"}},
                    "pcbs": {"p": {"uuid": "p", "board": "b"}},
                }
            }
        )
    )
    records = []

    def row(kind, uid, **body):
        header = {"type": kind, "id": uid}
        records.append(compact(header) + "||" + compact(body) + "|\n")

    row("DOCHEAD", "lib", docType="FOOTPRINT", uuid="lib")
    row(
        "PAD",
        "pad",
        layerId=1,
        num="1",
        centerX=30,
        centerY=10,
        padAngle=20,
        specialPad=[],
        plated=True,
        hole={"holeType": "ROUND", "width": 0, "height": 0},
        padOffsetX=0,
        padOffsetY=0,
        relativeAngle=0,
        defaultPad={"padType": "RECT", "width": 20, "height": 10},
        topSolderExpansion=1,
        bottomSolderExpansion=2,
        topPasteExpansion=1,
        bottomPasteExpansion=2,
    )
    row("POLY", "line", layerId=3, path=[10, 30, "L", 40, 50], width=1)
    row(
        "STRING",
        "text",
        layerId=3,
        x=8,
        y=15,
        text="ABC",
        angle=30,
        mirror=False,
        fontSize=50,
    )
    row("DOCHEAD", "p", docType="PCB", uuid="p")
    for i, kind in [
        (1, "TOP"),
        (2, "BOTTOM"),
        (3, "TOP_SILKSCREEN"),
        (4, "BOTTOM_SILKSCREEN"),
    ]:
        row(
            "LAYER",
            compact(["LAYER", i]),
            layerType=kind,
            use=True,
            locked=False,
            layerName=kind,
        )
    row("NET", compact(["NET", "n"]))
    row("COMPONENT", "u", layerId=1, x=200, y=300, angle=0, locked=False)
    row(
        "ATTR",
        "fp",
        parentId="u",
        key="Footprint",
        value="lib",
        valueVisible=False,
        keyVisible=False,
        locked=False,
    )
    row(
        "ATTR",
        "ref",
        parentId="u",
        key="Designator",
        value="U1",
        layerId=3,
        x=225,
        y=340,
        angle=30,
        mirror=False,
        fontFamily="JetBrains Mono",
        fontSize=40,
        strokeWidth=5,
        bold=True,
        locked=False,
        keyVisible=False,
        valueVisible=True,
    )
    row("PAD_NET", compact(["PAD_NET", "u", "1", "pad"]), padNet="n")
    (tmp_path / "board.epcb2").write_text("".join(records))
    return EasyEDADesign.from_file(path)


def test_standalone_pose_fields_remain_independent():
    fp = Footprint("standalone")
    fp.at_x, fp.at_y, fp.at_angle, fp.layer = 2, 4, -90, "B.Cu"
    assert (fp.at_x, fp.at_y, fp.at_angle, fp.layer) == (2, 4, -90, "B.Cu")


@pytest.mark.parametrize("preload", [True, False])
def test_native_pose_refresh_and_double_flip(design, preload):
    board = design.pcb
    fp = board.footprints[0]
    stream = design.project.source.streams["board.epcb2"]
    baseline = stream.encode()
    low = Design(stream.documents())
    if preload:
        pad = fp.pads[0]
        ref = fp.get_property_object("Reference")
        line = fp.fp_lines[0]
        text = fp.fp_texts[0]
        assert pad.copper.centroid.coords[0] == pytest.approx((230 * MIL, -310 * MIL))

    def sync():
        fp._sync_pose(low.parts["U1"][1], low.attrs["u"])

    low.relocate("U1", (10, 20, 450), movable={"U1"})
    sync()
    low.flip("U1", movable={"U1"})
    sync()
    if not preload:
        pad = fp.pads[0]
        ref = fp.get_property_object("Reference")
        line = fp.fp_lines[0]
        text = fp.fp_texts[0]
    assert fp.pads[0] is pad and board.pad("U1", "1") is pad
    assert fp.get_property_object("Reference") is ref
    assert fp.fp_lines[0] is line and fp.fp_texts[0] is text
    assert fp.layer == "B.Cu" and fp.at_angle == 90
    assert pad.center == pytest.approx((10 + 10 * MIL, 20 - 30 * MIL))
    assert pad.board_bounds.center == pytest.approx(pad.center)
    assert pad.copper.centroid.coords[0] == pytest.approx(pad.center)
    assert (pad.at_x, pad.at_y, pad.at_angle) == pytest.approx((30 * MIL, 10 * MIL, 70))
    assert pad.layers == ["B.Cu", "B.Mask", "B.Paste"]
    assert (ref.at_x, ref.at_y, ref.at_angle) == pytest.approx(
        (25 * MIL, 40 * MIL, -30)
    )
    assert ref.layer == line.layer == text.layer == "B.SilkS"
    assert ref.is_mirrored and text.is_mirrored
    assert (ref.font_family, ref.bold) == ("JetBrains Mono", True)
    assert ref.font_size == pytest.approx(40 * MIL)
    assert ref.stroke_width == pytest.approx(5 * MIL)
    assert (text.at_y, text.at_angle) == pytest.approx((15 * MIL, 150))
    assert line.start_y == pytest.approx(30 * MIL)
    low.flip("U1", movable={"U1"})
    sync()
    assert fp.layer == "F.Cu" and pad.layers == ["F.Cu", "F.Mask", "F.Paste"]
    assert pad.center == pytest.approx((10 - 10 * MIL, 20 - 30 * MIL))
    assert pad.at_angle == 110 and ref.layer == line.layer == text.layer == "F.SilkS"
    assert not ref.is_mirrored and not text.is_mirrored
    assert line.start_y == pytest.approx(-30 * MIL)
    assert ref.at_y == pytest.approx(-40 * MIL)
    assert stream.encode() == baseline and fp._atom.body["x"] == 200
    assert board._footprint_attrs["u"]["Designator"].body["angle"] == 30


def test_field_writes_apply_to_authorized_candidate_only(design):
    sibling = design.fork()
    fp = design.pcb.footprints[0]
    p = fp.pads[0]
    with pytest.raises(ValueError):
        fp.at_x = 10
    design.pcb.authorize(nets=[], movable=["U1"])
    fp.at_x = 10
    fp.at_y = 20
    fp.at_angle = -270
    fp.layer = "B.Cu"
    assert (fp.at_x, fp.at_y, fp.at_angle) == pytest.approx((10, 20, 90))
    assert fp.layer == "B.Cu" and p.center == pytest.approx(
        (10 + 10 * MIL, 20 - 30 * MIL)
    )
    old = sibling.pcb.footprints[0]
    assert (old.at_x, old.at_y, old.at_angle) == pytest.approx(
        (200 * MIL, -300 * MIL, 0)
    )
    assert old.layer == "F.Cu"
    design.pcb.discard_geometry()
    assert fp.layer == "F.Cu" and p.center == pytest.approx(old.pads[0].center)


def test_discard_then_read_previously_unloaded_children(design):
    board = design.pcb
    fp = board.footprints[0]
    board.authorize(nets=[], movable=["U1"])
    fp.layer = "B.Cu"
    board.discard_geometry()
    assert fp.layer == "F.Cu" and fp.pads[0].layers[0] == "F.Cu"
    assert fp.pads[0].center == pytest.approx((230 * MIL, -310 * MIL))
    assert fp.fp_texts[0].layer == "F.SilkS" and not fp.fp_texts[0].is_mirrored
    ref = fp.get_property_object("Reference")
    assert ref.layer == "F.SilkS" and not ref.is_mirrored
    assert (ref.at_x, ref.at_y) == pytest.approx((25 * MIL, -40 * MIL))


@pytest.mark.parametrize("bad", ["graphic", "attribute"])
def test_incomplete_child_refresh_preserves_loaded_geometry(design, bad):
    board = design.pcb
    fp = board.footprints[0]
    pad = fp.pads[0]
    ref = fp.get_property_object("Reference")
    line = fp.fp_lines[0]
    low = Design(design.project.source.streams["board.epcb2"].documents())
    low.flip("U1", movable={"U1"})
    if bad == "attribute":
        low.attrs["u"]["Designator"]["layerId"] = 999999
    else:
        fp.fp_lines.clear()
    with pytest.raises(ValueError):
        fp._sync_pose(low.parts["U1"][1], low.attrs["u"])
    assert fp.layer == "F.Cu" and pad.layers[0] == "F.Cu"
    assert pad.center == pytest.approx((230 * MIL, -310 * MIL))
    assert ref.layer == line.layer == "F.SilkS"
    assert not ref.is_mirrored


def test_failed_flip_keeps_prior_move_and_next_flip_can_succeed(design):
    board = design.pcb
    fp = board.footprints[0]
    board.authorize(nets=[], movable=["U1"])
    fp.at_x = 10
    before = design.updates()
    line = fp.fp_lines.pop()
    with pytest.raises(ValueError):
        board.flip("U1")
    assert fp.layer == "F.Cu" and fp.at_x == pytest.approx(10)
    assert design.updates() == before
    fp.fp_lines.append(line)
    board.flip("U1")
    assert fp.layer == "B.Cu" and line.layer == "B.SilkS"
    assert design.updates() != before
