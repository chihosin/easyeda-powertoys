"""Library objects with live lists, persisted metadata and source isolation."""

from pathlib import Path
from runpy import run_path

import easyeda_powertoys as sdk
import pytest
from easyeda_powertoys.eprj3 import inventory

fixture = run_path(str(Path(__file__).parents[1] / "library/test_sdk15_library.py"))


def test_detached_fields_order_reassignment_and_bounds():
    fp = sdk.EasyEDAFootprint()
    other = sdk.EasyEDAFootprint()
    view = fp.objects
    assert fp.uuid is fp.descr is fp.tags is fp.height is None
    assert fp.clearance is fp.zone_connect is fp.solder_mask_margin is None
    assert fp.solder_paste_margin is fp.solder_paste_margin_ratio is None
    assert fp.duplicate_pad_numbers_are_jumpers is None and not fp.embedded_fonts
    fp.name, fp.uuid, fp.layer = "R1", "id", "B.Cu"
    fp.locked = fp.placed = fp.embedded_fonts = True
    fp.duplicate_pad_numbers_are_jumpers = False
    fp.descr, fp.tags, fp.height = "part", "low", 1.1
    fp.solder_mask_margin, fp.solder_paste_margin = 0.1, -0.1
    fp.solder_paste_margin_ratio = -0.05
    fp.clearance, fp.zone_connect = 0.2, 2
    fp.custom_properties["source"] = "manual"
    assert not other.custom_properties and other.height is None
    assert fp.description == "part" and fp.tags == "low" and fp.layer == "B.Cu"
    assert fp.locked and fp.placed and fp.duplicate_pad_numbers_are_jumpers is False
    assert (fp.height, fp.clearance, fp.zone_connect) == (1.1, 0.2, 2)
    assert (
        fp.solder_mask_margin,
        fp.solder_paste_margin,
        fp.solder_paste_margin_ratio,
    ) == (0.1, -0.1, -0.05)
    fp.attr = ["dnp", "exclude_from_bom", "exclude_from_pos_files", "exclude_from_sim"]
    assert (
        fp.is_dnp
        and fp.is_excluded_from_bom
        and fp.is_excluded_from_pos_files
        and fp.is_excluded_from_sim
    )
    prop = sdk.Property("Reference", "D1")
    fp.properties = [prop]
    assert fp.reference == "D1" and fp.upsert_property("Reference", "D2") is prop
    fp.pads = [
        sdk.Pad("1", sdk.PadType.SMD, sdk.PadShape.RECT, 10, 10, size_x=2, size_y=1)
    ]
    line = sdk.FpLine(20, 5, 22, 6)
    fp.fp_lines = [line]
    assert view.to_list() == [prop, line, fp.pads[0]]
    assert fp.get_bounds().max_x == 22 and "22.0000" in fp.to_svg()
    assert not other.objects
    assert fp.remove_object(line)
    assert fp.get_bounds().max_x == 11


def test_detached_auxiliary_object_order_is_library_order():
    from easyeda_powertoys.footprint_metadata import (
        Constraint,
        ExtrudedModel,
        FpEllipse,
        FpEllipseArc,
        Model,
        PadNameGroup,
    )

    fp = sdk.EasyEDAFootprint()
    view = fp.objects
    model = fp.add_object(Model("a.step"))
    group = fp.add_object(PadNameGroup(("1", "2")))
    constraint = fp.add_object(Constraint("horizontal"))
    fp.extruded_models.append(ExtrudedModel(overall_height=3))
    fp.jumper_pad_groups.append(PadNameGroup(("3", "4")))
    fp.fp_ellipses.append(FpEllipse(1, 2, 3, 2))
    fp.fp_ellipse_arcs.append(FpEllipseArc(1, 2, 3, 2))
    assert view.to_list() == [
        fp.fp_ellipses[0],
        fp.fp_ellipse_arcs[0],
        constraint,
        group,
        fp.jumper_pad_groups[0],
        model,
        fp.extruded_models[0],
    ]
    assert not fp.remove_object(Model("a.step"))
    assert fp.remove_object(model) and not fp.models
    with pytest.raises(TypeError):
        fp.add_object(ExtrudedModel())


def test_placed_constructor_keeps_opaque_metadata():
    raw = ["footprint", "R"]
    placed = sdk.Footprint(
        "R",
        _raw_sexp=raw,
        _has_embedded_files=True,
        _embedded_files_unknown=["file"],
        _unknown_atoms=["future"],
    )
    assert placed._raw_sexp is raw and placed._has_embedded_files
    assert placed._embedded_files_unknown == ["file"] and placed._unknown_atoms == [
        "future"
    ]
    assert not sdk.Footprint("R")._unknown_atoms


def saved(root, path="data:font/ttf;base64,AA==", *, numbered=False):
    manifest = fixture["project"](root).manifest
    record = fixture["record"]
    attachment = record("OBJ", "font", path=path, fileName="a.ttf")
    prop = record("ATTR", "p", key="Manufacturer", value="XY", parentId="")
    for f in (root / "pcb/board.epcb2", *root.glob("*.esch2")):
        lines = f.read_text().splitlines(keepends=True)
        if numbered:
            for n in range(1, 5):
                copy = lines[2].replace('"hole"', f'"p{n}"', 1)
                lines.insert(3, copy.replace('"num":""', f'"num":"{n}"'))
        lines.insert(3, attachment + prop)
        f.write_text(
            "".join(lines).replace(
                '"Footprint":"fp"',
                '"Footprint":"fp","3D Model":"parts/r.step","3D Model Title":"R"',
            )
        )
    return manifest


def test_saved_models_attachments_and_native_attributes(tmp_path):
    path = saved(tmp_path / "src")
    before = inventory(path.parent)
    fp = sdk.EasyEDAFootprint(path)
    (model,) = fp.models
    assert model.path == "parts/r.step" and model.device_uuid == "d"
    assert model.status == "missing" and model.title == "R"
    assert model.source.document_uuid == "d" and model.source.digest == fp.source.digest
    (attachment,) = fp.embedded_files
    assert fp.embedded_fonts and attachment.name == "a.ttf"
    assert attachment.source.document_uuid == "fp"
    assert (
        fp.custom_properties["Manufacturer"] == fp.get_property("Manufacturer") == "XY"
    )
    assert list(fp.objects)[-2:] == [model, attachment]
    with pytest.raises(TypeError):
        fp.custom_properties["Manufacturer"] = "bad"
    for name in (
        "name",
        "uuid",
        "height",
        "attr",
        "pads",
        "models",
        "layer",
        "_library",
    ):
        with pytest.raises(AttributeError):
            setattr(fp, name, None)
        with pytest.raises(AttributeError):
            delattr(fp, name)
    assert inventory(path.parent) == before


def test_bad_attachment_does_not_poison_saved_definition(tmp_path):
    path = saved(tmp_path / "src", "blob:missing")
    before = inventory(path.parent)
    fp = sdk.EasyEDAFootprint(path)
    for _ in range(2):
        with pytest.raises(ValueError, match="blob"):
            _ = fp.embedded_files
        assert fp.get_property("Manufacturer") == "XY" and len(fp.pads) == 1
    assert inventory(path.parent) == before


def test_explicit_declarations_round_trip_outside_project(tmp_path):
    from easyeda_powertoys.footprint_metadata import (
        Constraint,
        ExtrudedModel,
        FpEllipse,
        FpEllipseArc,
        PadNameGroup,
    )
    from easyeda_powertoys.pcb_graphics import FillType, Stroke

    path = saved(tmp_path / "src", numbered=True)
    before = inventory(path.parent)
    base = sdk.EasyEDAFootprint(path)
    draft = sdk.EasyEDAFootprint()
    draft.height = 1.2
    draft.clearance = 0.2
    draft.solder_mask_margin = 0.03
    draft.solder_paste_margin = -0.04
    draft.solder_paste_margin_ratio = -0.05
    draft.zone_connect = 2
    draft.duplicate_pad_numbers_are_jumpers = False
    draft.fp_ellipses = [FpEllipse(1, 2, 3, 2, stroke=Stroke(0.1), fill=FillType.YES)]
    draft.fp_ellipse_arcs = [FpEllipseArc(1, 2, 3, 2)]
    draft.extruded_models.append(ExtrudedModel(overall_height=1.2))
    draft.constraints.append(Constraint("horizontal"))
    draft.jumper_pad_groups.append(PadNameGroup(("1", "2")))
    draft.net_tie_pad_groups.append(PadNameGroup(("3", "4")))
    out = tmp_path / "declarations.json"
    base.write_declarations(out, draft)
    copy = sdk.EasyEDAFootprint(path).with_declarations(out)
    assert not base.fp_ellipses and base.height is None
    assert copy.height == 1.2 and copy.clearance == 0.2
    assert copy.solder_mask_margin == 0.03 and copy.solder_paste_margin == -0.04
    assert copy.solder_paste_margin_ratio == -0.05 and copy.zone_connect == 2
    assert copy.duplicate_pad_numbers_are_jumpers is False
    assert copy.fp_ellipses[0].get_bounds().width == pytest.approx(6.1)
    assert copy.fp_ellipse_arcs[0].get_bounds().height == pytest.approx(2)
    assert copy.fp_ellipses[0].is_filled
    assert copy.jumper_pad_groups[0].pad_names == ("1", "2")
    assert copy.net_tie_pad_groups[0].pad_names == ("3", "4")
    assert copy.extruded_models[0].overall_height == 1.2
    assert copy.constraints[0] == draft.constraints[0]
    assert copy.objects.first(FpEllipse) is copy.fp_ellipses[0]
    assert inventory(path.parent) == before
    with pytest.raises(FileExistsError):
        base.write_declarations(out, draft)
    with pytest.raises(ValueError):
        base.write_declarations(path.parent / "bad.json", draft)
    assert inventory(path.parent) == before


def test_declarations_reject_bad_values_binding_drift_and_unknown_records(tmp_path):
    import json

    path = saved(tmp_path / "src")
    base = sdk.EasyEDAFootprint(path)
    draft = sdk.EasyEDAFootprint()
    out = tmp_path / "review.json"
    draft.height = True
    with pytest.raises(ValueError):
        base.write_declarations(out, draft)
    assert not out.exists()
    draft.height = 1.0
    base.write_declarations(out, draft)
    raw = json.loads(out.read_bytes())
    raw["binding"]["revision"] = "v0"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="binding"):
        base.with_declarations(bad)
    assert base.with_declarations(out).height == 1.0
    for f in (path.parent / "pcb/board.epcb2", *path.parent.glob("*.esch2")):
        lines = f.read_text().splitlines(keepends=True)
        lines.insert(3, fixture["record"]("FUTURE", "future", height=2))
        f.write_text("".join(lines))
    with pytest.raises(ValueError, match="Stale"):
        base.with_declarations(out)
    with pytest.raises(ValueError, match="FUTURE"):
        _ = sdk.EasyEDAFootprint(path).height


def test_layer_override_and_standalone_drill_metadata(tmp_path):
    from easyeda_powertoys.pad import (
        DrillLayerSpan,
        DrillProps,
        FrontBackOptBool,
        PadCustomOptions,
        Padstack,
        PadstackLayer,
        PostMachiningProps,
        TeardropParameters,
        ZoneLayerConnections,
    )

    args = {
        "backdrill": DrillProps(0.3, DrillLayerSpan("F.Cu", "In1.Cu")),
        "back_post_machining": PostMachiningProps("counterbore", 0.6, 0.2),
        "teardrops": TeardropParameters(enabled=True),
        "custom_options": PadCustomOptions("outline", "circle"),
        "zone_layer_connections": ZoneLayerConnections(("B.Cu",)),
        "tenting": FrontBackOptBool(False, True),
        "padstack": Padstack("custom", [PadstackLayer("B.Cu", "oval", (1, 2))]),
    }
    pad = sdk.Pad("1", sdk.PadType.THRU_HOLE, sdk.PadShape.CIRCLE, 1, 2, **args)
    assert all(getattr(pad, k) is value for k, value in args.items())
    path = run_path(str(Path(__file__).parents[2] / "test_pcb.py"))["board"](
        tmp_path / "src"
    ).manifest
    board = path.parent / "b.epcb2"
    board.write_text(
        board.read_text().replace(
            '"specialPad":[]',
            '"specialPad":[{"startLayer":1,"endLayer":1,"pad":{"padType":"OVAL","width":8,"height":14}}]',
        )
    )
    placed = sdk.EasyEDAPcb(path).footprints[0].pads[0]
    assert placed.padstack.mode == "custom"
    (override,) = placed.padstack.layers
    assert override.layer == "B.Cu" and override.shape == "oval"
    assert override.size == pytest.approx((0.2032, 0.3556))
    assert placed.land(2).bounds[2] - placed.land(2).bounds[0] == pytest.approx(0.3556)


def test_footprint_shape_layer_and_identity():
    from easyeda_powertoys.footprint import FpArc, FpCircle, FpRect
    from easyeda_powertoys.pcb_graphics import FillType, Stroke

    fp = sdk.EasyEDAFootprint()
    arc = fp.add_object(FpArc(0, 0, 1, 1, 2, 0))
    rect = fp.add_object(FpRect(0, 0, 2, 1, "B.SilkS", Stroke(0.1), FillType.SOLID))
    circle = fp.add_object(
        FpCircle(0, 0, 2, 0, "F.SilkS", Stroke(0.1), FillType.NO, "C")
    )
    assert arc.layer == "F.SilkS" and arc.to_svg()[0].startswith("<path")
    assert rect.is_filled and not circle.is_filled and circle.uuid == "C"
    assert circle.radius == 2 and fp.get_bounds().max_x == pytest.approx(2.05)
    assert fp.objects.to_list() == [arc, circle, rect]


def test_standalone_preview_preserves_dimensions_and_local_coordinates():
    from xml.etree.ElementTree import fromstring

    fp = sdk.EasyEDAFootprint()
    fp.add_object(sdk.FpLine(-2, 4, 5, 7))
    root = fromstring(fp.to_svg())
    assert root.attrib["viewBox"] == "0 0 7 3"
    assert root.attrib["width"] == "7mm" and root.attrib["height"] == "3mm"
    assert root[0].get("transform") == "translate(2 -4)"
    assert root[0].get("d") == "M-2.0000 4.0000 L5.0000 7.0000"
