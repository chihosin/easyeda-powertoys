"""Independent in-memory edits and saved Pro symbol fragments."""

from pathlib import Path
from runpy import run_path
from xml.etree import ElementTree as ET

import easyeda_powertoys as sdk
import pytest


def test_standalone_properties_and_library_membership():
    symbol = sdk.LibSymbol("R")
    library = sdk.EasyEDASymbolLib()
    assert library.add_symbol(symbol) is None
    assert library["R"] is symbol
    assert not symbol.set_property_value("Reference", "R")
    assert symbol.set_property_value("Reference", "R", create=True)
    ref = symbol.get_property("Reference")
    assert ref.is_reference and symbol.upsert_property("Reference", "U") is ref
    assert ref.value == "U"
    ref.value = "R"
    assert symbol.reference == "R"
    assert symbol.upsert_property("Value", "10k").id == 1
    assert symbol.upsert_property("Vendor", "B").id == 5
    assert symbol.upsert_property("Type", "A", property_id=12).id == 12
    assert symbol.upsert_property("MPN", "Y").id == 13
    assert symbol.remove_property("Vendor") and not symbol.remove_property("Vendor")
    assert library.remove_symbol("R") and not library.remove_symbol("R")
    assert not library


def test_fragments_select_style_unit_order_and_escape_xml():
    pin = sdk.SymPin("input", "inverted", 2, 3, 90, 2, "A & B", number="1")
    ctx = sdk.SvgRenderContext(precision=2, stroke="red", fill="blue")
    circle = sdk.SymCircle(0, 0, 1, fill=sdk.SymFill(sdk.SymFillType.OUTLINE))
    common = sdk.LibSubSymbol("S_0", unit=0, circles=[circle])
    part = sdk.LibSubSymbol(
        "S_2",
        unit=2,
        pins=[pin],
        rectangles=[sdk.SymRectangle(2, 1, 0, -1)],
        arcs=[sdk.SymArc(0, 0, 1, 1, 2, 0)],
        polylines=[sdk.SymPolyline([(0, 0), (1, 2)])],
        beziers=[sdk.SymBezier([(0, 0), (1, 1), (2, 0)])],
        texts=[sdk.SymText("<t>")],
    )
    sym = sdk.LibSymbol("S", subsymbols=[common, part])
    assert sym.to_svg(ctx) == circle.to_svg(ctx)
    assert not sym.to_svg(ctx, unit=2, style=1)
    assert sym.to_svg(ctx, unit=2) == common.to_svg(ctx) + part.to_svg(ctx)
    elements = list(map(ET.fromstring, sym.to_svg(ctx, unit=2)))
    assert [v.tag for v in elements] == [
        "circle",
        "rect",
        "polyline",
        "path",
        "path",
        "line",
        "circle",
        "text",
        "text",
        "text",
    ]
    assert elements[0].get("fill") == "blue" and elements[1].get("stroke") == "red"
    assert (
        elements[5].get("y2") == "5.00"
        and elements[-2].text == "A & B"
        and elements[-1].text == "<t>"
    )
    assert sdk.SymPin("input", "line", 1, 1, hide=True).to_svg() == []
    assert sdk.SymBezier().to_svg(ctx) == []
    assert len(sdk.SymTextBox("Hello").to_svg(ctx)) == 2
    lib = sdk.EasyEDASymbolLib(symbols=[sym])
    assert ET.fromstring(lib.symbol_to_svg("S", unit=2)).tag.endswith("svg")


def test_bound_definitions_reject_direct_mutation_and_preserve_native_pin_anchors(
    tmp_path,
):
    fixture = run_path(str(Path(__file__).parents[1] / "library/test_sdk15_library.py"))
    root = tmp_path / "source"
    p = fixture["project"](root)
    f = root / "pcb/board.epcb2"
    body = f.read_text().replace('"display":false', '"display":true')
    body = body.replace(
        '"key":"Pin Name"',
        '"key":"Pin Name","valueVisible":true,"x":6,"y":3,"align":"RIGHT_MIDDLE"',
    )
    marker = fixture["head"]("DEVICE", "d").strip()
    body = body.replace(marker, fixture["field"]("A", "Value", "Saved") + marker)
    f.write_text(body)
    library = sdk.EasyEDASymbolLib.from_file(p.manifest)
    sym = library[0]
    (pin,) = sym.get_all_pins()
    assert sym.to_svg() == pin.to_svg()
    line, text = map(ET.fromstring, pin.to_svg())
    assert (line.get("x2"), line.get("y2")) == ("0.7620", "-1.5240")
    assert (text.get("x"), text.get("y"), text.get("text-anchor"), text.text) == (
        "1.5240",
        "-0.7620",
        "end",
        "Data",
    )
    for action in [
        lambda: library.remove_symbol("Symbol"),
        lambda: library.add_symbol(sdk.LibSymbol("X")),
        lambda: sym.remove_property("Value"),
        lambda: sym.upsert_property("Value", "Other"),
        lambda: sym.set_property_value("Value", "Other"),
        lambda: setattr(sym.get_property("Value"), "value", "Other"),
    ]:
        with pytest.raises(TypeError, match="transaction"):
            action()
    assert sym.value == "Saved" and f.read_bytes() == body.encode()
