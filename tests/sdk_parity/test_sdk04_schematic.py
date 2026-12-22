"""Public page and placement behavior on the graph's synthetic reused block."""

import json
from pathlib import Path
from runpy import run_path

import pytest
from easyeda_powertoys import (
    AmbiguousLookupError,
    EasyEDADesign,
    EasyEDASchematic,
    SchSymbol,
    SchWire,
)

samples = run_path(str(Path(__file__).parents[1] / "test_schematic.py"))
fixture = samples["fixture"]


def test_occurrences_share_source_without_losing_overlays(tmp_path):
    design = EasyEDADesign.from_file(fixture(tmp_path))
    root, left, right = design.schematic_instances()
    assert root.schematic is design.top_schematic
    assert root.sheet_path == root.sheet_path_uuids == "/"
    assert root.is_top_level and not left.is_top_level
    assert (left.instance_index, left.sheet_count, right.sheet_number) == (2, 3, 3)
    assert left.parent_sheet_instance_path == root.sheet_instance_path == "sch_$root"
    assert left.sheet_instance_path == "sch_$root~a_$child"
    assert right.sheet_instance_path == "sch_$root~b_$child"
    assert left.sheet_symbol is root.schematic.sheets[0]
    assert left.sheet_symbol_uid == "a"
    assert left.sheet_symbol.pins[0].name == "IN"
    assert left.schematic is right.schematic
    assert left.source_key == right.source_key == str(tmp_path / "child.esch2")
    assert left.schematic.symbols[0].value == "1k"
    assert left.view.symbols[0].value == "A1"
    assert right.view.symbols[0].value == "B1"
    assert left.view.symbols[0].source.instance_path == left.sheet_instance_path
    assert (
        left.view.symbols[0].get_property_object("Value").source.path.name
        == "instances.eins"
    )
    assert left.view is design.schematic_instances()[1].view
    assert list(root.schematic.walk_sheets()) == [
        (s, left.schematic) for s in root.schematic.sheets
    ]
    assert [(s.reference, p) for s, p, _ in root.schematic.walk_symbols()] == [
        ("R1", "/root/a"),
        ("R1", "/root/b"),
    ]


def test_member_selection_properties_geometry_and_lookup(tmp_path):
    fixture(tmp_path)
    sch = EasyEDASchematic.from_file(tmp_path / "child.esch2")
    assert len(sch) == 1 and sch.uuid == "child"
    (symbol,) = sch
    assert sch.get_symbol_by_reference("R1") is symbol is sch.objects.first(SchSymbol)
    assert sch.get_symbol_by_reference("R2") is None
    assert sch.get_symbols_by_lib_id(symbol.lib_id) == [symbol]
    assert sch.get_lib_symbol_for_symbol(symbol) is sch.get_lib_symbol(symbol.lib_id)
    assert symbol.get_property("Reference") == "R1"
    assert symbol.get_property("Missing") is None
    assert symbol.get_property_value("Missing", "?") == "?"
    assert symbol.get_property_object("Value") is sch.properties.first(key="Value")
    assert [pin.number for pin in symbol.pins] == ["1", "2", "3"]
    assert symbol.pins[2].at_x == sch.no_connects[0].at_x == pytest.approx(10.16)
    assert (symbol.at_x, symbol.at_y, symbol.at_angle) == (5.08, 0, 0)
    assert symbol.on_board and not symbol.dnp and not symbol.mirror
    assert sch.objects.count(SchWire) == 2
    assert sch.wires[0].start == (0, 0)
    assert sch.wires[0].end == (5.08, 0)
    assert [l.text for l in sch.labels] == ["LOCAL", "GND"]
    assert sch.hierarchical_labels[0].text == "IN"
    assert sch.global_labels[0].text == "GND"
    root = EasyEDASchematic.from_file(tmp_path / "root.esch2")
    assert root.buses[0].members == ("D3", "D2", "D1", "D0")
    assert root.bus_entries[0].at_y == -1.27


def test_multiple_pages_in_block_reused_from_another_board(tmp_path):
    doc, component, symbol = samples["doc"], samples["component"], samples["symbol"]
    profile = {
        "boards": {k: {"uuid": k, "title": k} for k in ("b", "c")},
        "schematics": {
            "sch": {"uuid": "sch", "board": "b"},
            "module": {"uuid": "module", "board": "c"},
        },
        "sheets": {
            k: {
                "uuid": k,
                "title": k,
                "schematic_uuid": "sch" if k == "root" else "module",
            }
            for k in ("root", "child", "other")
        },
    }
    path = tmp_path / "test.eprj3"
    path.write_text(json.dumps({"profile": profile}))
    (tmp_path / "root.ecfg").write_text(doc("SCH", "sch"))
    block = symbol("block", 17, [])
    (tmp_path / "module.ecfg").write_text(block + doc("SCH", "module"))
    root = doc("SCH_PAGE", "root") + component("a", 0, "block", Designator="U1")
    root += component("b", 100, "block", Designator="U2")
    (tmp_path / "root.esch2").write_text(block + root)
    for page in ("child", "other"):
        body = doc("SCH_PAGE", page) + component(
            "r", 0, "res", Designator="R1", **{"Unique ID": page}
        )
        (tmp_path / (page + ".esch2")).write_text(body + symbol("res", 2, [("A", 0)]))
    design = EasyEDADesign.from_file(path, board="b")
    root, left, left2, right, right2 = design.schematic_instances()
    assert [s.uuid for s in design.schematics] == ["root", "child", "other"]
    assert left.schematic is right.schematic is design.schematics[1]
    assert root.schematic.sub_schematics["child.esch2"] is left.schematic
    assert [p.view.symbols[0].reference for p in (left, right)] == ["R1$U1", "R1$U2"]
    assert left.schematic.symbols[0].reference == "R1"
    assert [p.sheet_path_uuids for p in (left, left2, right, right2)] == [
        "/a/child/",
        "/a/other/",
        "/b/child/",
        "/b/other/",
    ]
    assert [path for _, path, _ in root.schematic.walk_symbols()] == [
        "/root/a/child",
        "/root/a/other",
        "/root/b/child",
        "/root/b/other",
    ]


def test_ambiguous_sheet_and_symbol_sources(tmp_path):
    fixture(tmp_path)
    path = tmp_path / "child.esch2"
    head, rest = path.read_text().split("\n", 1)
    path.write_text(
        head
        + "\n"
        + samples["component"](
            "duplicate", 50, "res", Designator="R1", **{"Unique ID": "other"}
        )
        + rest
    )
    root = EasyEDASchematic.from_file(tmp_path / "root.esch2")
    with pytest.raises(AmbiguousLookupError) as failure:
        root.get_sheet_by_name("Same")
    assert [s.record_id for s in failure.value.sources] == ["a", "b"]
    child = root.sub_schematics["child.esch2"]
    with pytest.raises(AmbiguousLookupError) as failure:
        child.get_symbol_by_reference("R1")
    assert [s.record_id for s in failure.value.sources] == ["duplicate", "r"]


def test_page_paths_flags_refresh_and_expression_provenance(tmp_path):
    fixture(tmp_path)
    path = tmp_path / "child.esch2"
    head, rest = path.read_text().split("\n", 1)
    fields = [("Add into BOM", "no"), ("Name", "={Value}"), ("Convert to PCB", "no")]
    path.write_text(
        head
        + "\n"
        + "".join(samples["attr"]("r", key, text) for key, text in fields)
        + rest
    )
    d = EasyEDADesign.from_file(tmp_path / "fixture.eprj3")
    root, left, right = d.schematic_instances()
    assert root.schematic.sheet_instances[0].path == "/"
    assert not left.schematic.sheet_instances
    assert right.sheet_symbol.instances[0].path == right.sheet_instance_path
    assert right.sheet_symbol.instances[0].page == "3"
    view = left.view
    symbol = view.symbols[0]
    assert not symbol.in_bom and not symbol.on_board and not symbol.dnp
    name = symbol.get_property_object("Name")
    assert name.raw_value == "={Value}" and name.value == "A1"
    assert name.source.path.name == "child.esch2"
    overlay = d.project.source.documents[left.sheet_instance_path][0]
    next(a for a in overlay.of("ATTR") if a.body["key"] == "Value").body["value"] = (
        "fresh"
    )
    d.refresh_netlist()
    assert view.symbols[0].value == "fresh"
    assert right.view.symbols[0].value == "B1"


def test_graph_junctions_ignore_unjoined_crossings(tmp_path):
    fixture(tmp_path)
    path = tmp_path / "root.esch2"
    head, rest = path.read_text().split("\n", 1)
    data = ""
    for name, x, y1, y2 in (
        ("branch", 10, -5, 0),
        ("cross", 5, -5, 5),
        ("arm", 10, 0, 10),
    ):
        data += samples["line"]("WIRE", name)
        data += samples["line"](
            "LINE", name + "-line", lineGroup=name, startX=x, startY=y1, endX=x, endY=y2
        )
    path.write_text(head + "\n" + data + rest)
    root = EasyEDASchematic.from_file(path)
    (junction,) = root.junctions
    assert (junction.at_x, junction.at_y) == (2.54, 0)
    assert {a.record_id for a in junction.sources} == {
        "left-line",
        "arm-line",
        "branch-line",
    }
    assert root.objects.first("SchJunction") is junction
