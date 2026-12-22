"""SVG and source mapping across occurrence views and saved definitions."""

from pathlib import Path
from runpy import run_path
from xml.etree import ElementTree as ET

import pytest
from easyeda_powertoys import (
    Drawing,
    EasyEDADesign,
    EasyEDALibrary,
    Project,
    draw_footprint,
    draw_page,
    draw_symbol,
)

fixture = run_path(str(Path(__file__).parents[2] / "test_schematic.py"))["fixture"]
library = run_path(str(Path(__file__).parents[1] / "library/test_sdk15_library.py"))
record = library["record"]


def test_instance_overlays_variables_and_issues(tmp_path):
    src = fixture(tmp_path)
    overlay = tmp_path / "instances.eins"
    overlay.write_text(
        overlay.read_text()
        .replace('"key":"Value"', '"key":"Value","x":10,"y":12')
        .replace('"valueVisible":false', '"valueVisible":true')
    )
    root = tmp_path / "root.esch2"
    root.write_text(
        root.read_text().replace(
            '"value":"${Label}', '"x":1,"y":2,"fontFamily":"Original","value":"${Label}'
        )
    )
    d = EasyEDADesign.from_file(src)
    top, left, right = d.schematic_instances()
    with pytest.raises(ValueError, match="instance"):
        draw_page(left.schematic)
    with pytest.raises(ValueError, match="instance"):
        draw_symbol(left.schematic.symbols[0])
    a = left.draw_page()
    b = draw_page(right.view)
    assert draw_page(left) == a == left.view.draw_page()
    for result, instance, text in [(a, left, "A1"), (b, right, "B1")]:
        assert result.layout["instance"] == instance.sheet_instance_path
        assert result.layout["source"]["document"] == "child"
        assert result.layout["source"]["digest"] == d.version
        assert result.layout["texts"][0]["source"]["path"] == "instances.eins"
        assert ET.fromstring(result.svg).find("{*}text").text == text
    left.view.symbols[0].set_property_value("Value", "<5k & 6k>")
    assert ET.fromstring(left.draw_page().svg).find("{*}text").text == "<5k & 6k>"
    assert right.draw_page().svg == b.svg
    result = top.draw_page()
    assert ET.fromstring(result.svg).find("{*}text").text == "Demo ${Unknown}"
    assert result.layout["font"] == "browser sans-serif"
    assert any("Original" in v["message"] for v in result.layout["issues"])
    assert {i["source"]["id"] for i in result.layout["issues"]} == {"text", "bus"}
    line = result.layout["texts"][0]["source"]["line"]
    assert (
        ET.fromstring(top.draw_page(texts={line: "override"}).svg).find("{*}text").text
        == "override"
    )
    with pytest.raises(ValueError, match="project"):
        draw_page(top, project=Project.read(src))


def test_placed_symbol_uses_exact_saved_part_and_source(tmp_path):
    d = EasyEDADesign.from_file(fixture(tmp_path))
    left = d.schematic_instances()[1]
    item = left.view.symbols[0]
    drawn = item.draw_symbol()
    assert drawn == draw_symbol(item, "1")
    assert drawn.layout["instance"] == left.sheet_instance_path
    assert drawn.layout["placement"]["id"] == item.uuid
    assert drawn.layout["source"]["document"] == item.lib_id
    assert drawn.layout["source"]["path"] == "child.esch2"
    assert drawn.layout["part"] == "1"
    assert [p["point"] for p in drawn.layout["pins"]] == [[0, 0], [10, 0], [20, 0]]
    with pytest.raises(ValueError, match="part"):
        draw_symbol(item, "other")
    d.refresh_netlist()
    with pytest.raises(ValueError, match="Detached"):
        item.draw_symbol()


def test_exact_multipart_selection_and_unsupported_source(tmp_path):
    p = library["project"](tmp_path / "source")
    old = EasyEDALibrary(p).symbol("s")
    assert old.draw_symbol() == draw_symbol(old, "A")
    pcb = p.manifest.parent / "pcb/board.epcb2"
    addition = (
        record("PART", "B", title="B")
        + record("CIRCLE", "circle", partId="B", centerX=30, centerY=-4, radius=2)
        + record("OBJ", "missing", partId="B", content="not-a-blob")
    )
    start = library["head"]("DEVICE", "d").strip()
    raw = pcb.read_text().replace(start, addition + start)
    raw = raw.replace(
        '"key":"Pin Name"', '"key":"Pin Name","x":3,"y":4,"valueVisible":true'
    )
    pcb.write_text(raw)
    lib = EasyEDALibrary.from_file(p.manifest)
    sym = lib.symbol("s")
    with pytest.raises(ValueError, match="part"):
        sym.draw_symbol()
    with pytest.raises(ValueError, match="part"):
        sym.draw_symbol("missing")
    a, b = sym.draw_symbol("A"), draw_symbol(sym, "B")
    assert a.layout["issues"] == [] and a.layout["texts"][0]["text"] == "Data"
    assert not b.layout["texts"]
    assert a.layout["pins"][0]["point"] == [3, 4]
    assert b.layout["part"] == "B" and not b.layout["pins"]
    assert ET.fromstring(b.svg).find("{*}circle").get("cx") == "30"
    assert b.layout["issues"][0]["source"]["id"] == "missing"
    assert b.layout["source"]["revision"] == sym.revision
    assert b.layout["diagnostics"] == ["s: unsupported OBJ"]
    with pytest.raises(ValueError, match="project"):
        draw_symbol(sym, "A", project=p)
    pcb.write_text(raw.replace('"partId":"A",', ""))
    with pytest.raises(ValueError, match="pin part"):
        EasyEDALibrary.from_file(p.manifest).symbol("s").draw_symbol("B")


def test_local_footprint_layers_drill_and_source(tmp_path):
    p = library["project"](tmp_path / "source")
    fp = EasyEDALibrary(p).footprint("fp")
    result = fp.draw_footprint()
    assert isinstance(result, Drawing) and draw_footprint(fp) == result
    assert result.svg == draw_footprint(p.documents["fp"][0])
    svg = ET.fromstring(result.svg)
    groups = {g.get("data-key"): g for g in svg.findall("{*}g")}
    assert list(groups) == result.layout["layers"] == ["BOTTOM", "TOP", "DRILLS"]
    drill = groups["DRILLS"].find("{*}path")
    assert drill.get("data-source") == "hole" and drill.get("data-plated") == "false"
    assert "A 0.508 0.508" in drill.get("d")
    assert svg.get("data-unit-nm") == "1000000"
    assert result.layout["source"]["document"] == "fp"
    assert result.layout["source"]["digest"] == p.digest
    assert result.layout["source"]["revision"] == fp.revision


def test_footprint_resource_and_layer_diagnostics(tmp_path):
    p = library["project"](tmp_path / "source")
    proto = library["head"]("FOOTPRINT", "aux") + record(
        "META", "META", title="Aux", source="aux"
    )
    unsupported = (
        record("REGION", "keep-out", layerId=1)
        + record("NEW_SHAPE", "custom", layerId=1)
        + record(
            "ATTR",
            "invisible",
            key="Hidden",
            parentId="$$root",
            value="Test",
            layerId=9,
        )
        + record("POLY", "auxiliary", layerId=71)
        + record("IMAGE", "logo", layerId=3)
        + record(
            "STRING",
            "label",
            layerId=3,
            text="example",
            x=0,
            y=0,
            angle=0,
            mirror=False,
            fontFamily="Unbundled",
            italic=False,
            fontSize=10,
            origin="LEFT_TOP",
        )
    )
    extra = p.manifest.parent / "additional.esch2"
    extra.write_text(proto + unsupported)
    fp = EasyEDALibrary.from_file(p.manifest).footprint("aux")
    with pytest.raises(ValueError, match="no drawable geometry.*additional.esch2"):
        fp.draw_footprint()
    extra.write_text(
        proto
        + unsupported
        + record(
            "LINE", "line", layerId=3, startX=1, startY=1, endX=3, endY=2, width=0.2
        )
    )
    fp = EasyEDALibrary.from_file(p.manifest).footprint("aux")
    layout = fp.draw_footprint().layout
    assert layout["excluded_layer_ids"] == [71]
    assert layout["layers"] == ["TOP_SILK"]
    assert {v["source"]["id"] for v in layout["issues"]} == {
        "keep-out",
        "custom",
        "logo",
        "label",
    }
    assert "label: Missing font Unbundled" in layout["diagnostics"]


def test_render_schematic_string_selects_exact_occurrence(tmp_path):
    from easyeda_powertoys import render_schematic_svg

    src = fixture(tmp_path)
    page = tmp_path / "root.esch2"
    page.write_text(
        page.read_text().replace(
            '"value":"${Label} ${Unknown}"',
            '"x":10,"y":10,"value":"${Label} ${Unknown} ${#}/${##}"',
        )
    )
    d = EasyEDADesign.from_file(src)
    top, left, right = d.schematic_instances()
    result = render_schematic_svg(
        top.schematic, project_vars={"Unknown": "A&B"}, sheet_count=3
    )
    assert ET.fromstring(result).find("{*}text").text == "Demo A&B 1/3"
    assert (
        render_schematic_svg(
            left.schematic,
            source_path=left.source_path,
            document_id=left.view.uuid,
            sheet_index=left.instance_index,
            sheet_count=left.sheet_count,
            sheet_path=left.sheet_path,
            sheet_instance_path=left.sheet_instance_path,
            sheet_name=left.sheet_name,
        )
        == left.draw_page().svg
    )
    assert render_schematic_svg(right) == right.draw_page().svg
    with pytest.raises(ValueError, match="instance"):
        render_schematic_svg(left.schematic)
    for name, value in {
        "document_id": "root",
        "source_path": top.source_path,
        "sheet_name": "not this",
        "sheet_path": "/no/",
        "sheet_instance_path": right.sheet_instance_path,
        "sheet_index": 3,
        "sheet_count": 2,
        "theme": object(),
        "options": object(),
        "render_options": object(),
    }.items():
        with pytest.raises(ValueError, match=name):
            render_schematic_svg(left.view, **{name: value})


def test_render_symbol_string_shared_options(tmp_path):
    from easyeda_powertoys import SymbolRenderOptions, render_symbol_svg

    p = library["project"](tmp_path / "source")
    src = p.manifest.parent / "pcb/board.epcb2"
    start = library["head"]("DEVICE", "d").strip()
    addition = (
        record("PART", "B", title="B")
        + record("CIRCLE", "c", partId="B", centerX=25, centerY=10, radius=5)
        + record(
            "ATTR",
            "field",
            partId="B",
            parentId="B",
            key="Value",
            valueVisible=True,
            value="R?",
            x=0,
            y=10,
        )
    )
    src.write_text(src.read_text().replace(start, addition + start))
    sym = EasyEDALibrary.from_file(p.manifest).symbol("s")
    assert render_symbol_svg(sym) == render_symbol_svg(sym, None, SymbolRenderOptions())
    assert ET.fromstring(render_symbol_svg(sym)).find("{*}circle") is None
    second = ET.fromstring(render_symbol_svg(sym, options=SymbolRenderOptions(unit=2)))
    assert second.find("{*}circle").get("r") == "5"
    assert second.find("{*}text") is None
    assert list(map(float, second.get("viewBox").split()))[2:] == [12, 12]
    cli = ET.fromstring(
        render_symbol_svg(
            sym, options=SymbolRenderOptions(unit=2, include_properties=True)
        )
    )
    assert cli.find("{*}text").text == "R?"
    with pytest.raises(ValueError, match="theme"):
        render_symbol_svg(sym, theme=object())
    with pytest.raises(TypeError, match="options"):
        render_symbol_svg(sym, options=object())
    for name, value in (("style", 1), ("unit", 3), ("margin_ratio", -1)):
        with pytest.raises(ValueError, match=name):
            render_symbol_svg(sym, options=SymbolRenderOptions(**{name: value}))


def test_table_fragments_are_scoped_in_mm(tmp_path):
    p = library["project"](tmp_path / "source")
    file = p.manifest.parent / "pcb/board.epcb2"
    start = library["head"]("DEVICE", "d").strip()
    addition = record("PART", "B", title="B") + record(
        "TABLE",
        "title",
        partId="B",
        startX=0,
        startY=0,
        colSizes=[100],
        rowSizes=[40],
        tableCell=[
            {
                "rowIndex": 0,
                "columnIndex": 0,
                "rowSpan": 1,
                "colSpan": 1,
                "value": "A & B",
            }
        ],
    )
    file.write_text(file.read_text().replace(start, addition + start))
    sym = EasyEDALibrary.from_file(p.manifest).symbol("s")
    assert "A &amp; B" not in "".join(sym.to_svg(unit=1))
    fragment = "".join(sym.to_svg(unit=2))
    group = ET.fromstring(fragment)
    assert group.attrib["transform"] == "scale(0.254)"
    assert group.find("path") is not None and "A &amp; B" in fragment
    assert sym.get_subsymbol(2).get_bounds().max_x == pytest.approx(25.4)
    file.write_text(file.read_text().replace('"rowSizes":[40]', '"rowSizes":[0]'))
    with pytest.raises(ValueError, match="Invalid table"):
        EasyEDALibrary.from_file(p.manifest).symbol("s").to_svg(unit=2)
