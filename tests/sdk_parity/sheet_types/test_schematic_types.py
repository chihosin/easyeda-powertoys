"""Bound Pro views, upstream value classes and plain in-memory construction."""

from pathlib import Path
from runpy import run_path
from xml.etree import ElementTree

import pytest
from easyeda_powertoys import EasyEDADesign, EasyEDASchematic
from easyeda_powertoys.easyeda_schematic import (
    SchBusEntry,
    SchGlobalLabel,
    SchHierarchicalLabel,
    SchLabel,
    SchSheet,
    SchSheetInstance,
    SchSheetProperty,
    SchSymbol,
    SchSymbolInstance,
    SchWire,
)
from easyeda_powertoys.schematic_types import (
    LabelShape,
    PinElectricalType,
    PinGraphicStyle,
    SchTextBox,
)

samples = run_path(str(Path(__file__).parents[2] / "test_schematic.py"))
fixture = samples["fixture"]
line = samples["line"]


def test_pin_values_and_style():
    assert len(PinElectricalType) == 12
    assert len(PinGraphicStyle) == 9
    assert PinElectricalType("unconnected") is PinElectricalType.NO_CONNECT
    assert PinGraphicStyle("clock_low") is PinGraphicStyle.CLOCK_LOW
    assert PinElectricalType.from_native("IN") is PinElectricalType.INPUT
    assert PinElectricalType.from_native("Power") is None
    assert PinGraphicStyle.from_native("NONE") is PinGraphicStyle.LINE


def test_standalone_objects_and_identity():
    page = EasyEDASchematic()
    first = SchWire([(1, 3), (2, 4)])
    second = SchWire([(1, 3), (2, 4)])
    assert page.add_object(first) is first
    assert not page.remove_object(second)
    assert page.wires == [first] and page.remove_object(first)
    assert not page.wires
    assert first.stroke.width == 0 and first.start_shape is None
    entry = SchBusEntry(1, 2, -3, 4)
    assert entry.size_x == -3 and entry.size_y == 4
    assert SchLabel("local").properties == []
    assert SchGlobalLabel("net", LabelShape.OUTPUT).shape is LabelShape.OUTPUT
    assert SchSheetProperty("K", "V", 1, 2, 30).at_angle == 30
    obj = SchTextBox("note", 1, 2, 90, 3, 4)
    assert page.add_object(obj) is obj
    assert page.text_boxes == [obj] and obj.get_bounds().center == (2.5, 4)
    with pytest.raises(TypeError):
        page.add_object(object())


def test_in_memory_variants_do_not_mutate_native(tmp_path):
    sym = SchSymbol(
        "x", instances=[SchSymbolInstance("p", "/1"), SchSymbolInstance("p", "/2")]
    )
    assert sym.convert == 1 and sym.body_style is None and sym.in_pos_files
    assert SchSymbol(body_style=2).convert == 2
    assert sym.set_property_value("Value", "1k", create=True) and sym.value == "1k"
    with pytest.raises(ValueError, match="multiple"):
        sym.set_variant_override("alt")
    v = sym.set_variant_override("alt", instance_path="/2", dnp=True, fields={"V": "a"})
    assert (
        sym.set_variant_override("alt", instance_path="/2", fields={"V": "b", "Z": "x"})
        is v
    )
    assert v.dnp and v.fields == [("V", "b"), ("Z", "x")]
    sym.set_variant_override("alt", instance_path="/2", replace_fields=True)
    assert not v.fields and not sym.instances[0].variants
    assert sym.remove_variant_override("alt", instance_path="/2")
    assert not sym.remove_variant_override("alt", instance_path="/2")
    d = EasyEDADesign.from_file(fixture(tmp_path))
    bound = d.schematic_instances()[1].view
    with pytest.raises(NotImplementedError):
        bound.symbols[0].set_variant_override("alt", dnp=True)
    with pytest.raises(NotImplementedError):
        bound.add_object(SchWire())
    with pytest.raises(NotImplementedError):
        bound.remove_object(bound.wires[0])
    assert not d.updates()


def test_load_page_and_native_graphics(tmp_path):
    src = fixture(tmp_path)
    path = tmp_path / "root.esch2"
    original = path.read_text().replace(
        '"value":"${Label}', '"x":1,"y":2,"value":"${Label}'
    )
    original = original.replace(
        '"lineGroup":"left"', '"lineGroup":"left","strokeWidth":2,"strokeStyle":"SOLID"'
    )
    insert = line(
        "POLY", "poly", points=[{"x": 1, "y": 2}, {"x": 3, "y": 4}], yAxisDirection="up"
    )
    path.write_text(
        original.replace(
            samples["doc"]("SYMBOL", "block").strip(),
            insert + samples["doc"]("SYMBOL", "block").strip(),
        )
    )
    root = EasyEDASchematic.load_page(path)
    assert (
        not root.placeholder and not root.load_diagnostics and root.source_path == path
    )
    assert EasyEDASchematic(src).uuid == "root"
    assert root.title_block.title == "Root"
    assert root.texts[0].text == "${Label} ${Unknown}"
    assert root.polylines[0].points == [(0.254, -0.508), (0.762, -1.016)]
    assert root.polylines[0].source.record_id == "poly"
    assert root.wires[0].stroke.width == 0.508
    assert root.wires[0].stroke.type.value == "solid"
    assert root.bus_entries[0].size_x is None
    assert root.sheets[0].size_x is None
    assert ElementTree.fromstring(root.to_svg()).tag.endswith("svg")
    empty = EasyEDASchematic.load_page(tmp_path / "missing.esch2")
    assert (
        not empty.symbols and empty.load_diagnostics[0].code == "sheet_file_unreadable"
    )
    with pytest.raises((ValueError, OSError)):
        EasyEDASchematic.from_file(tmp_path / "missing.esch2")


def test_source_coordinates_and_typed_pins(tmp_path):
    fixture(tmp_path)
    path = tmp_path / "child.esch2"
    raw = path.read_text().replace(
        '"key":"NET"', '"key":"NET","fontSize":4,"align":"LEFT_BOTTOM"'
    )
    raw = raw.replace(
        '"key":"Designator"',
        '"key":"Designator","x":5,"y":6,"rotation":90,"yAxisDirection":"up"',
    )
    raw = raw.replace(
        '"x":0,"y":0,"yAxisDirection":"up","partId":"1"',
        '"x":0,"y":0,"yAxisDirection":"up","partId":"1","pinShape":"NONE"',
    )
    path.write_text(raw + samples["attr"]("p1", "Pin Type", "BI"))
    page = EasyEDASchematic.from_file(path)
    s = page.symbols[0]
    p = s.get_property_object("Reference")
    assert (p.at_x, p.at_y, p.at_angle) == (1.27, -1.524, 90)
    assert s.pins[0].electrical_type is PinElectricalType.BIDIRECTIONAL
    assert (
        s.pins[0].graphic_style is PinGraphicStyle.LINE
        and s.pins[0].native_type == "BI"
    )
    assert page.labels[0].effects.font.size_y == 1.016
    assert page.labels[0].effects.hide
    assert len(page.symbol_instances) == 2
    assert {p.path for p in page.symbol_instances} == {
        samples["FIRST"],
        samples["SECOND"],
    }
    assert page.global_labels[0].shape is None
    assert page.global_labels[0].get_property_value("Global Net Name") == "GND"


def test_placement_constructor_and_label_collections():
    symbol = SchSymbol("L", "N", 1, 2, 90, "y", 2, dnp=True, in_bom=False)
    assert (symbol.at_x, symbol.at_y, symbol.at_angle, symbol.unit) == (1, 2, 90, 2)
    assert symbol.dnp and not symbol.in_bom and symbol.on_board
    sheet = SchSheet(1, 2, 3, 4, on_board=False, instances=[SchSheetInstance()])
    assert (sheet.at_x, sheet.at_y, sheet.size_x, sheet.size_y) == (1, 2, 3, 4)
    assert not sheet.on_board and not sheet.instances[0].variants
    sheet.upsert_property("Sheet name", "Child")
    sheet.upsert_property("Sheetfile", "child.esch2")
    assert (sheet.sheet_name, sheet.sheet_file) == ("Child", "child.esch2")
    page = EasyEDASchematic()
    page.add_object(SchHierarchicalLabel("a"))
    page.add_object(SchGlobalLabel("b"))
    assert page.objects.count(SchGlobalLabel) == 1


def test_bound_label_and_instance_data_do_not_accept_untracked_edits(tmp_path):
    d = EasyEDADesign.from_file(fixture(tmp_path))
    page = d.schematic_instances()[1].view
    label = page.global_labels[0]
    original = label.get_property_value("Global Net Name")
    with pytest.raises(AttributeError):
        label.properties[0].value = "changed"
    with pytest.raises(AttributeError):
        label.properties.clear()
    with pytest.raises(AttributeError):
        page.symbols[0].instances[0].variants.clear()
    assert original == label.get_property_value("Global Net Name")
    assert not d.updates()
