"""Public symbol reads on standalone values and real embedded definitions."""

from pathlib import Path
from runpy import run_path

import easyeda_powertoys as sdk
import pytest

fixture = run_path(str(Path(__file__).parents[1] / "test_sdk15_library.py"))


def test_public_constructors_and_read_contract():
    ref = sdk.SymProperty("Reference", "R")
    name = sdk.SymProperty("Value", "Res", 1)
    footprint = sdk.SymProperty("Footprint", "0603", 2)
    assert ref.is_reference and name.is_value and footprint.is_footprint
    assert name.get_bounds().width == pytest.approx(3 * 1.27 * 0.7)
    pin = sdk.SymPin("passive", "line", 1, 2, 90, 3, name="IN", number="1")
    assert pin.end_point == pytest.approx((1, 5))
    body = sdk.LibSubSymbol("Res_2_1", unit=2, style=1, pins=[pin])
    common = sdk.LibSubSymbol("Res_0_0", unit=0)
    s = sdk.LibSymbol(
        "Res", properties=[ref, name, footprint], subsymbols=[common, body]
    )
    assert body.is_demorgan and common.is_common and s.has_demorgan
    assert s.get_subsymbol(2, 1) is body and s.unit_count == 2
    assert s.get_all_pins() == [pin]
    assert s.get_bounds().height == pytest.approx(3)
    assert s.get_property("Reference") is ref and s.reference == "R"
    assert list(s.iter_properties()) == [ref, name, footprint]
    assert (s.value, s.footprint, s.description, s.datasheet) == ("Res", "0603", "", "")
    assert s.get_property_value("Unknown", "?") == "?"
    empty = sdk.LibSymbol("Test")
    assert (empty.unit_count, empty.value, empty.reference) == (1, "Test", "U")


def test_local_projection_preserves_source_and_native_keys(tmp_path):
    root = tmp_path / "demo"
    project = fixture["project"](root)
    doc = root / "pcb/board.epcb2"
    record = fixture["record"]
    common = {"partId": "A", "parentId": "A"}
    fields = record(
        "ATTR",
        "design",
        key="Designator",
        value="J?",
        x=2,
        y=3,
        rotation=90,
        keyVisible=True,
        valueVisible=False,
        **common,
    )
    fields += record("ATTR", "docs", key="UserDocLink", value="local.pdf", **common)
    fields += record("ATTR", "value", key="Value", value="10k", **common)
    fields += record(
        "RECT", "outline", partId="A", dotX1=-10, dotX2=10, dotY1=-10, dotY2=10
    )
    marker = fixture["head"]("DEVICE", "d").strip()
    doc.write_text(doc.read_text().replace(marker, fields + marker))
    design = sdk.EasyEDADesign.from_file(project.manifest)
    symbol = design.library.symbol_lib["Symbol"]
    assert type(symbol) is sdk.LibSymbol
    assert (
        symbol.value == "10k"
        and symbol.reference == "J?"
        and symbol.datasheet == "local.pdf"
    )
    assert symbol.footprint == ""  # Device binding belongs to the placement.
    prop = symbol.get_property("Reference")
    assert type(prop) is sdk.SymProperty and prop is symbol.get_property("Designator")
    assert (
        prop.source.record_id == "design"
        and prop.is_reference
        and prop.show_name
        and prop.hide
    )
    assert (prop.at_x, prop.at_y, prop.at_angle) == pytest.approx((0.508, -0.762, 90))
    assert symbol.get_property("Pin Name") is None
    assert [p.key for p in symbol.iter_properties()] == [
        "Designator",
        "UserDocLink",
        "Value",
    ]
    unit = symbol.get_subsymbol()
    assert (
        type(unit) is sdk.LibSubSymbol and not unit.is_common and not unit.is_demorgan
    )
    assert unit.rectangles[0].source.record_id == "outline"
    assert symbol.get_bounds().width == pytest.approx(5.08)
    (pin,) = unit.pins
    assert type(pin) is sdk.SymPin and symbol.get_all_pins()[0] is pin
    assert pin.end_point == pytest.approx((0.762, -1.524))
    assert symbol is design.top_schematic.lib_symbols[0]


def test_unit_property_conflicts_do_not_mask_pin_data(tmp_path):
    root = tmp_path / "demo"
    project = fixture["project"](root)
    doc = root / "pcb/board.epcb2"
    record = fixture["record"]
    body = record("PART", "B", title="B")
    for part in ("A", "B"):
        body += record(
            "ATTR", "value" + part, partId=part, parentId="", key="Value", value=part
        )
    marker = fixture["head"]("DEVICE", "d").strip()
    raw = doc.read_text().replace(marker, body + marker)
    raw = raw.replace('"key":"Pin Name"', '"key":"Pin Name","valueVisible":false')
    raw = raw.replace('"key":"Pin Number"', '"key":"Pin Number","valueVisible":true')
    doc.write_text(raw)
    symbol = sdk.EasyEDADesign.from_file(project.manifest).library.symbol("s")
    with pytest.raises(sdk.AmbiguousLookupError) as error:
        symbol.get_property("Value")
    assert [s.record_id for s in error.value.sources] == ["valueA", "valueB"]
    assert symbol.pin_names_hide and not symbol.pin_numbers_hide
    assert symbol.get_subsymbol(1).pins[0].name == "Data"
    assert not symbol.get_subsymbol(2).pins


def test_svg_symbol_selection_and_non_overwriting_library_export(tmp_path):
    from xml.etree import ElementTree

    p = fixture["project"](tmp_path / "source")
    lib = sdk.EasyEDALibrary(p)
    symbols = lib.symbol_lib
    with pytest.raises(ValueError):
        symbols.symbol_to_svg("Symbol", unit=1, part_id=2)
    with pytest.raises(ValueError):
        symbols.symbol_to_svg("absent")
    with pytest.raises(ValueError):
        symbols.to_svg(p.manifest.parent / "output")
    output = tmp_path / "symbols"
    expected = symbols.symbol_to_svg("Symbol", part_id=1)
    assert symbols.to_svg(output) == {"Symbol": {1: expected}}
    assert (output / "Symbol_unit1.svg").read_text() == expected
    with pytest.raises(FileExistsError):
        symbols.to_svg(output)
    (fp,) = lib.footprints
    assert fp.reference is None and fp.value is None
    assert fp.get_property_value("Unknown", "none") == "none"
    assert ElementTree.fromstring(fp.to_svg()).tag.endswith("svg")
