"""Exercise the original A/B constructors and public functions in an isolated install."""

import csv
import importlib
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def calls(api, enums):
    pin = api.KiCadNetlistTerminal("C1", 1)
    net = api.KiCadNet("GND", terminals=[pin], aliases=["VSS"])
    component = api.KiCadNetlistComponent("C1")
    logical = api.KiCadNetlist(nets=[net], components=[component])
    assert logical.get_net("VSS") is net and logical.get_net("unknown") is None
    assert logical.get_component("C1") is component and pin.pin == "1"
    mapping = {5: "GND"}
    table = api.NetTable(mapping)
    mapping.clear()
    assert table.name_of(api.NetRef(5)) == "GND" and not table.resolve(None)
    assert not api.NetRef() and bool(api.NetRef(0))
    pad = api.Pad("1", enums.PadType.SMD, enums.PadShape.RECT, 1, 0)
    fp = api.Footprint("test", pads=[pad])
    assert fp.get_property_value("absent", "missing") == "missing"
    assert not fp.set_property_value("Trial", "v")
    assert fp.set_property_value("Trial", "v", create=True)
    items = []
    view = api.KiCadObjectCollection(lambda: items).of_type("Footprint")
    assert not view
    items.append(fp)
    assert view.first(layer="F.Cu") is fp and view.count(api.Footprint) == 1
    transform = api.FootprintTransform(0, 0, 90)
    assert transform.map_point(1, 0)[1] == -1 and api.rotate_point(1, 0, 90)[1] == 1
    sch = api.KiCadSchematic()
    symbol = api.LibSymbol("X")
    for svg in [api.render_symbol_svg(symbol), api.render_schematic_svg(sch)]:
        assert ET.fromstring(svg).tag.split("}")[-1] == "svg"
    objects = [
        api.KiCadPcb(),
        api.KiCadFootprint(),
        api.KiCadSymbolLib(),
        symbol,
        api.LibSubSymbol("X"),
        api.SymProperty("Reference", "R1"),
        api.SymPin(api.PinElectricalType.INPUT, api.PinGraphicStyle.LINE, 0, 0),
        view,
        sch,
        api.SchSymbol(),
        api.SchWire(),
        api.SchBus(),
        api.SchBusEntry(),
        api.SchJunction(),
        api.SchNoConnect(),
        api.SchLabel(),
        api.SchGlobalLabel(),
        api.SchHierarchicalLabel(),
        api.SchSheet(),
        fp,
        transform,
        pad,
        api.Zone(),
        api.Segment(0, 0, 1, 1, 0.2, "F.Cu", api.NetRef(name="GND")),
        api.Via(0, 1, 0.6, 0.3),
        api.Arc(0, 0, 1, 1, 2, 0, 0.2, "B.Cu"),
        api.GrLine(0, 0, 1, 1),
        api.GrArc(0, 0, 1, 1, 2, 0),
        api.Layer(0, "F.Cu", enums.LayerType.SIGNAL),
        api.Net(5, "GND"),
        api.NetRef(),
        table,
        api.KiCadProject(),
        api.BoundingBox(),
        api.KiCadDesign(),
        api.KiCadSchematicInstance(0, 1, 1, sch, None, "top", "/", "/"),
        pin,
        api.KiCadNetEndpoint("1", "pin"),
        net,
        component,
        api.KiCadLibPart("lib", "part"),
        api.KiCadLibPartPin("1", "GND"),
        api.KiCadDesignSheet(1, "main", "1"),
        api.KiCadDesignMetadata(),
        logical,
    ]
    return [type(x).__name__ for x in objects] + [
        "rotate_point",
        "render_symbol_svg",
        "render_schematic_svg",
        "__version__",
    ]


if __name__ == "__main__":
    package = importlib.import_module("kicad_monkey")
    names = calls(package, importlib.import_module("kicad_monkey.kicad_base"))
    # Follow the frozen scope column order used by surface_matrix.build.
    with Path(sys.argv[1]).open(encoding="utf-8-sig", newline="") as stream:
        scope = csv.reader(stream)
        next(scope)
        expected = {row[0] for row in scope if row[4] in ("A", "B")}
    assert set(names) == expected and len(names) == len(expected)
    print(
        json.dumps(
            {"path": package.__file__, "version": package.__version__, "calls": names},
            indent=2,
        )
    )
