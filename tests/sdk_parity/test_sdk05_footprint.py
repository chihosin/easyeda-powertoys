"""Placement, object identity and standalone footprint behavior."""

from dataclasses import FrozenInstanceError

import pytest
from easyeda_powertoys.footprint import (
    Footprint,
    FootprintPlacement,
    FootprintTransform,
    Property,
    rotate_point,
)
from easyeda_powertoys.pcb_graphics import GrLine


@pytest.mark.parametrize("layer", ["F.Cu", "B.Cu"])
def test_scale_rotate_translate_already_mirrored_children(layer):
    f = Footprint("R", layer, 12, 7, 90)
    assert f.transform.map_point(1, -2) == pytest.approx((10, 6))
    assert rotate_point(3, 4, 90, 1, 3) == pytest.approx((0, 5))
    assert not f.has_native_transform
    t = FootprintTransform(12, 7, 90, 2, 3)
    f.transform = t
    assert f.has_native_transform and f.transform == t
    assert t.map_vector(1, -2) == pytest.approx((-6, -2))
    assert t.unmap_point(6, 5) == pytest.approx((1, -2))
    assert t.conjugate_pad_scale(90) == pytest.approx((3, 2))
    assert t.linear_scale == 2.5 and not t.is_uniform_scale
    assert FootprintTransform(scale_x=1 + 1e-10).is_unit_scale
    with pytest.raises(FrozenInstanceError):
        t.scale_x = 1


@pytest.mark.parametrize(
    "args", [{"x_mm": float("nan")}, {"scale_x": 0}, {"scale_y": -1}]
)
def test_invalid_transform(args):
    with pytest.raises(ValueError):
        FootprintTransform(**args)


def test_placement_property_identity_and_live_objects():
    placement = FootprintPlacement("/p", "sheet", "a")
    f = Footprint("R", placement=placement, attr=["exclude_from_bom"])
    assert (f.path, f.sheetname, f.sheetfile) == ("/p", "sheet", "a")
    assert placement and not FootprintPlacement()
    assert f.is_excluded_from_bom and not f.is_dnp
    assert not f.is_excluded_from_pos_files and not f.is_excluded_from_sim
    view = f.objects
    assert not view and f.get_property("missing") is None
    assert f.get_property_value("missing", "?") == "?"
    assert not f.set_property_value("Value", "R")
    assert f.set_property_value("Value", "R", create=True)
    prop = f.get_property_object("Value")
    assert prop is f.upsert_property("Value", "22R")
    assert prop.value == "22R" and f.get_property("value") is None
    duplicate = Property("Value", "22R")
    assert not f.remove_object(duplicate)
    assert f.add_object(duplicate) is duplicate
    assert view.to_list() == list(f.iter_properties()) == [prop, duplicate]
    assert f.remove_property("Value") and f.get_property_object("Value") is duplicate
    assert f.remove_object(duplicate) and not view
    with pytest.raises(TypeError):
        f.add_object("bad")


def test_variant_merge_and_bounds():
    f = Footprint("R", at_x=10, at_y=5, at_angle=90)
    assert f.get_bounds().is_empty
    edge = GrLine(1, 2, 4, 3)
    f.fp_lines.append(edge)
    assert f.outline_items() == [edge]
    assert f.get_bounds().center == pytest.approx((12.5, 2.5))
    v = f.set_variant_override("a", dnp=True, fields={"x": "1"})
    assert (
        f.set_variant_override("a", exclude_from_sim=False, fields={"x": "2", "y": "3"})
        is v
    )
    assert v.dnp and v.exclude_from_sim is False
    assert [(a.name, a.value) for a in v.fields] == [("x", "2"), ("y", "3")]
    f.set_variant_override("a", replace_fields=True)
    assert not v.fields and f.remove_variant_override("a")
    assert not f.remove_variant_override("a")


def test_standalone_pad_frame_and_object_identity():
    from easyeda_powertoys.pad import Pad, PadShape, PadType

    pad = Pad("1", PadType.SMD, PadShape.RECT, 2, -3, size_x=1, size_y=2)
    f = Footprint("SMD", layer="B.Cu", at_x=10, at_y=5, at_angle=90, pads=[pad])
    assert f.objects.first(Pad) is pad
    assert f.get_bounds().center == pytest.approx((7, 3))
    assert f.get_bounds().width == pytest.approx(2)
    assert f.remove_object(pad) and f.add_object(pad) is pad


def test_bottom_outline_and_property_resolution(tmp_path):
    import json

    from easyeda_powertoys import EasyEDADesign

    path = tmp_path / "local.eprj3"
    path.write_text(
        json.dumps(
            {
                "profile": {
                    "boards": {"b": {"uuid": "b", "title": "B"}},
                    "pcbs": {"p": {"uuid": "p", "board": "b"}},
                }
            }
        )
    )

    def row(kind, uid, **body):
        return json.dumps({"type": kind, "id": uid}) + "||" + json.dumps(body) + "|\n"

    (tmp_path / "board.epcb2").write_text(
        row("DOCHEAD", "h", docType="PCB", uuid="p")
        + row(
            "COMPONENT",
            "r",
            layerId=2,
            angle=90,
            x=500,
            y=-200,
            locked=True,
            attrs={"Add into BOM": "no", "Unique ID": "abc"},
        )
        + row("ATTR", "fp", parentId="r", key="Footprint", value="f")
        + row("ATTR", "ref", parentId="r", key="Designator", value="R10")
        + row("ATTR", "name", parentId="r", key="Name", value="={Manufacturer Part}")
        + row("ATTR", "part", parentId="r", key="Manufacturer Part", value="123")
        + row("DOCHEAD", "def", docType="FOOTPRINT", uuid="f")
        + row("META", "meta", title="SMD")
        + row(
            "PAD",
            "p",
            layerId=1,
            plated=True,
            hole={"holeType": "ROUND", "width": 0, "height": 0},
        )
        + row(
            "PAD",
            "mount",
            layerId=12,
            plated=False,
            hole={"holeType": "ROUND", "width": 10, "height": 10},
        )
        + row("POLY", "a", layerId=11, path=[0, 100, "ARC", 180, 200, 100], width=2)
        + row("POLY", "s", layerId=3, path=[0, 100, "L", 200, 100], width=2)
    )
    d = EasyEDADesign.from_file(path)
    (f,) = d.pcb.footprints
    assert f.locked and f.path == "abc" and f.library_link == "f"
    assert (
        f.get_property_value("Reference") == "R10"
        and f.get_property("Footprint") == "SMD"
    )
    assert (
        f.get_property("Value") == "123"
        and f.get_property_object("Value").raw_value == "={Manufacturer Part}"
    )
    assert f.is_excluded_from_bom and not f.is_dnp
    assert "smd" in f.attr and "through_hole" not in f.attr
    assert f.fp_lines[0].layer == "B.SilkS"
    (edge,) = f.outline_items()
    assert edge is f.fp_arcs[0]
    assert edge.start == pytest.approx((0, 2.54))
    assert edge.mid == pytest.approx((2.54, 0))
    assert edge.source.instance_path == "r"
    assert f.transform.map_point(*edge.start) == pytest.approx((15.24, 5.08))
    assert d.fork().pcb.footprints[0].fp_arcs[0] is not edge
    with pytest.raises(TypeError):
        f.set_property_value("Value", "oops")
