"""Exercise public standalone construction and the boundary to saved Pro data."""

from pathlib import Path
from runpy import run_path
from xml.etree import ElementTree

import easyeda_powertoys as sdk
import pytest


def test_symbol_property_ids_identity_and_first_removal():
    obj = sdk.SchSymbol()
    props = obj.properties
    for ordinal, key in enumerate(
        ("Reference", "Value", "Footprint", "Datasheet", "Description", "MPN")
    ):
        item = obj.upsert_property(key, "v")
        assert type(item) is sdk.SymProperty
        assert item.id == ordinal and props[-1] is item
        assert obj.upsert_property(key, "b") is item
    obj.upsert_property("other", "v", property_id=27)
    assert obj.upsert_property("next", "x").id == 28
    props.append(sdk.SymProperty("Value", "backup", 1))
    assert obj.remove_property("Value") and obj.value == "backup"
    assert obj.properties is props


def test_detached_graph_hierarchy():
    main = sdk.EasyEDASchematic()
    child = sdk.EasyEDASchematic()
    main.uuid = "root"
    main.source_path = Path("file.esch2")
    main.add_object(sdk.SchSheet(uuid="unloaded"))
    block = main.add_object(sdk.SchSheet(uuid="node"))
    block.upsert_property("Sheetfile", "child")
    main.sub_schematics["child"] = child
    lib = child.add_object(sdk.LibSymbol("L:origin"))
    renamed = child.add_object(sdk.LibSymbol("alternate"))
    original = lib.upsert_property("Reference", "U")
    obj = child.add_object(sdk.SchSymbol("origin", "alternate"))
    prop = obj.upsert_property("Reference", "U1")
    child.add_object(sdk.SchSymbol(properties=[sdk.SymProperty("Reference", "U1")]))
    assert child.get_symbol_by_reference("U1") is obj
    assert child.get_lib_symbol_for_symbol(obj) is renamed
    assert list(child.properties)[:2] == [original, prop]
    assert list(main.walk_sheets()) == [(block, child)]
    assert next(main.walk_symbols()) == (obj, "/root/node", child)
    block.on_board = False
    assert not list(main.walk_symbols(include_off_board_sheets=False))
    assert next(child.walk_symbols())[1] == ""
    item = sdk.EasyEDASchematicInstance(1, 1, 1, child, None, "child", "/", "/")
    assert item.source_key == f"schematic-object:{id(child)}" and item.view is child


def test_logical_snapshot_first_match():
    a = sdk.EasyEDANet("A", aliases=["GND"])
    b = sdk.EasyEDANet("GND")
    c = sdk.EasyEDANetlistComponent("J1")
    nl = sdk.EasyEDANetlist([a, b], [c, sdk.EasyEDANetlistComponent("J1")])
    assert nl.get_net("GND") is a and nl.get_component("J1") is c
    assert nl.get_net("absent") is nl.get_component("absent") is None


def test_standalone_edits_and_svg():
    pin = sdk.SymPin("input", "line", 1, 2)
    pin.name = "A&B"
    body = sdk.LibSubSymbol("body")
    body.pins = [pin]
    lib = sdk.LibSymbol("<sym>")
    lib.subsymbols = [body]
    assert lib.get_all_pins() == [pin]
    svg = ElementTree.fromstring(sdk.render_symbol_svg(lib))
    assert "A&B" in "".join(svg.itertext())
    for item in (
        sdk.SchLabel(),
        sdk.SchHierarchicalLabel(),
        sdk.SchGlobalLabel(),
        sdk.SchBus(),
        sdk.SchBusEntry(),
        sdk.SchWire(),
        sdk.SchJunction(),
        sdk.SchNoConnect(),
        sdk.SchSheetPin(),
    ):
        item.uuid = "local"
        assert item.uuid == "local"


def test_bound_rejects_untracked_updates(tmp_path):
    fixture = run_path(str(Path(__file__).parents[2] / "test_schematic.py"))["fixture"]
    design = sdk.EasyEDADesign.from_file(fixture(tmp_path))
    view = design.schematic_instances()[1].view
    sym = view.symbols[0]
    for obj, key in (
        (view, "wires"),
        (view, "uuid"),
        (sym, "at_x"),
        (sym, "source"),
        (view.wires[0], "points"),
        (view.labels[0], "text"),
        (view.lib_symbols[0], "name"),
        (view.lib_symbols[0].get_all_pins()[0], "name"),
    ):
        with pytest.raises(AttributeError):
            setattr(obj, key, None)
    assert not design.updates()


def test_symbol_library_collection_and_recovery(tmp_path, monkeypatch):
    a, b = (
        sdk.LibSymbol(
            k, subsymbols=[sdk.LibSubSymbol("part", circles=[sdk.SymCircle(0, 0, 1)])]
        )
        for k in ("A", "B")
    )
    library = sdk.EasyEDASymbolLib()
    library.symbols = [a, b]
    output = tmp_path / "svg"
    native = Path.open

    def fail_second(path, *args, **kwargs):
        if path.name == "B_unit1.svg":
            raise OSError("failed second export")
        return native(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", fail_second)
        with pytest.raises(OSError, match="failed second"):
            library.to_svg(output)
    assert not output.exists()
    assert list(library.to_svg(output)) == ["A", "B"]
    with pytest.raises(FileExistsError):
        library.to_svg(output)
    assert len(list(output.iterdir())) == 2


def test_standalone_fields_drawing_and_aliases():
    part = sdk.LibSubSymbol("body", rectangles=[sdk.SymRectangle(0, 0, 5, 4)])
    lib = sdk.LibSymbol("IC", subsymbols=[part])
    lib.upsert_property("Reference", "U & 2")
    lib.upsert_property("Value", "hidden").hide = True
    options = sdk.SymbolRenderOptions(include_properties=True)
    rendered = ElementTree.fromstring(sdk.render_symbol_svg(lib, options=options))
    text = "".join(rendered.itertext())
    assert "U & 2" in text and "hidden" not in text
    page = sdk.EasyEDASchematic()
    page.add_object(lib)
    symbol = page.add_object(sdk.SchSymbol("IC", at_x=11, at_y=12))
    symbol.upsert_property("Reference", "U1")
    page.add_object(sdk.SchWire([(1, 2), (3, 4)]))
    page.add_object(sdk.SchLabel("A&B", 1, 2))
    svg = ElementTree.fromstring(page.to_svg())
    assert len(svg.findall(".//{*}polyline")) == 1
    assert "A&B" in "".join(svg.itertext())
    assert any(el.get("transform") for el in svg.iter() if el.tag.endswith("}g"))
    symbol.lib_id = "missing"
    with pytest.raises(ValueError, match="missing"):
        page.to_svg()


def test_library_inherited_bodies_keep_identity(tmp_path):
    library = sdk.EasyEDASymbolLib()
    for unit in (1, 2):
        if not library:
            library.add_symbol(sdk.LibSymbol("base"))
        library["base"].subsymbols.append(
            sdk.LibSubSymbol("part", unit, circles=[sdk.SymCircle(1, 2, unit)])
        )
    library.add_symbol(sdk.LibSymbol("child", extends="base"))
    assert "child" in library.symbol_to_svg("child", unit="2", part_id=2)
    assert list(library.to_svg()["child"]) == [1, 2]
    assert not library["child"].subsymbols
    opts = sdk.SymbolRenderOptions(unit=2)
    with pytest.raises(ValueError, match="unit"):
        library.symbol_to_svg("child", part_id=5, options=opts)
    assert opts.unit == 2
    library["base"].subsymbols.clear()
    library["base"].extends = "child"
    with pytest.raises(ValueError, match="yclic"):
        library.to_svg(tmp_path / "cycle")
    assert not (tmp_path / "cycle").exists()


def test_named_symbol_pin_and_variant_field_order():
    pin = sdk.SchSymbolPin("7", "P7", "GPIO")
    assert (pin.number, pin.uuid, pin.alternate) == ("7", "P7", "GPIO")
    symbol = sdk.SchSymbol(instances=[sdk.SchSymbolInstance("root", "/1")])
    variant = symbol.set_variant_override("A", fields={"first": "0"})
    variant.fields.append(("first", "1"))
    symbol.set_variant_override("A", fields={"first": "new", "extra": "x"})
    assert variant.fields == [("first", "new"), ("first", "new"), ("extra", "x")]
    saved = symbol.instances[0].variants
    assert symbol.remove_variant_override("A")
    assert saved == [variant] and not symbol.instances[0].variants


def test_missing_symbol_sources(tmp_path, caplog):
    assert not sdk.EasyEDASymbolLib.from_files([tmp_path / "missing.eprj3"])
    assert not sdk.EasyEDASymbolLib.from_directory(tmp_path / "absent")
    assert "missing.eprj3" in caplog.text and "absent" in caplog.text
    with pytest.raises((ValueError, OSError)):
        sdk.EasyEDASymbolLib.from_file(tmp_path / "missing.eprj3")


def test_local_symbol_text_orientation_and_page_variable():
    sheet = sdk.EasyEDASchematic()
    pin = sdk.SymPin(
        sdk.PinElectricalType.INPUT,
        sdk.PinGraphicStyle.LINE,
        0,
        0,
        number="1",
        name="INPUT",
    )
    body = sdk.LibSubSymbol("body", pins=[pin])
    sheet.add_object(sdk.LibSymbol("chip", subsymbols=[body]))
    sheet.add_object(sdk.SchSymbol("chip", at_x=10, at_y=20))
    sheet.add_object(sdk.SchLabel("${name}", 2, 2))
    root = ElementTree.fromstring(sheet.to_svg(project_vars={"name": "A&B"}))
    assert root.find("{*}text").text == "A&B"
    group = root.find("{*}g")
    assert "scale(1 -1)" in group.get("transform")
    labels = group.findall("{*}text")
    assert [x.text for x in labels] == ["1", "INPUT"]
    assert all("scale(1 -1)" in x.get("transform", "") for x in labels)
