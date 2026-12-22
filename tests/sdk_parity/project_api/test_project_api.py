"""Design entry points, instance navigation, diagnostics and detached JSON."""

import json
from pathlib import Path
from runpy import run_path

import pytest
from easyeda_powertoys import (
    AmbiguousLookupError,
    EasyEDADesign,
    EasyEDAProject,
    StaleDesignError,
)

fixture = run_path(str(Path(__file__).parents[2] / "test_schematic.py"))["fixture"]


@pytest.mark.parametrize(
    ("method", "file"),
    [
        ("from_pcb_file", "board.epcb2"),
        ("from_schematic_file", "root.esch2"),
        ("from_schematic_file", "config.ecfg"),
        ("from_project_file", "fixture.eprj3"),
    ],
)
def test_typed_entries_bind_the_owning_board(tmp_path, method, file):
    path = fixture(tmp_path)
    open_design = getattr(EasyEDADesign, method)
    with open_design(path=tmp_path / file) as design:
        assert design.project_path == path
        assert design.board_uuid == "board"
        assert design.top_schematic.uuid == "root"
        assert design.pcb_path == tmp_path / "board.epcb2"
    with pytest.raises(ValueError):
        open_design(
            tmp_path / ("root.esch2" if method == "from_pcb_file" else "board.epcb2")
        )


def test_project_snapshot_remains_detached(tmp_path):
    path = fixture(tmp_path)
    raw = json.loads(path.read_text())
    raw.update(extra={"key": [1]}, text_variables={"Model №": "Test ✓"})
    path.write_text(json.dumps(raw))
    project = EasyEDAProject.from_file(path)
    assert project.directory == path.parent
    assert project.get_path("profile.boards.board.title") == "board"
    assert project.get_path("missing.field", "default") == "default"
    assert project.exact_source_text_variables() == (("Model №", "Test ✓"),)
    assert project.top_level_sheets() == [("root.esch2", "Same")]
    assert project.root_sheet_name("./root.esch2") == "Same"
    assert project.root_sheet_name("child.esch2") == "Root"
    project.get_path("extra.key").clear()
    project.to_json()["profile"].clear()
    path.write_text("{}")
    assert project.to_json() == raw


def test_navigation_preserves_occurrences(tmp_path):
    d = EasyEDADesign.from_file(fixture(tmp_path))
    root, left, right = d.schematic_instances()
    assert d.root_sheet_name == "Same"
    assert d.schematic_instances_for(left.schematic) == [left, right]
    assert d.schematic_instances_for(tmp_path / "child.esch2") == [left, right]
    assert d.find_schematic_instances(
        sheet_name=left.sheet_name,
        sheet_instance_path="/" + right.sheet_instance_path + "/",
    ) == [right]
    assert d.find_schematic_instances(sheet_path="", schematic=d.top_schematic) == [
        root
    ]
    assert d.child_schematic_instances(root) == [left, right]
    assert d.child_schematic_instances(root.sheet_instance_path) == [left, right]
    assert d.parent_schematic_instance(left) == root
    assert d.parent_schematic_instance("/" + right.sheet_instance_path) == root
    assert d.parent_schematic_instance("no-such-page") is None
    assert d.parent_schematic_instance(root) is None
    assert d.find_schematic_instances(sheet_path="Same") == [left, right]
    with pytest.raises(AmbiguousLookupError):
        d.parent_schematic_instance("Same")
    assert d.find_schematic_instances(schematic=d.fork().top_schematic) == []


def test_graph_json_and_diagnostics(tmp_path):
    d = EasyEDADesign.from_file(fixture(tmp_path))
    netlist, graph = d.to_netlist_and_graph()
    assert netlist is d.to_netlist()
    assert graph["baseline"] == d.version and len(graph["groups"]) == len(netlist.nets)
    assert d.schematic_diagnostics() == []
    assert [entry.code for entry in d.netlist_diagnostics()] == [
        "BUS_MEMBERS_UNRESOLVED"
    ]
    raw = d.to_netlist_json()
    assert raw["schema"] == "easyeda_monkey.netlist.a0"
    assert raw["generator"] == raw["design"]["tool"] == "easyeda_powertoys"
    assert [c["designator"] for c in raw["components"]] == ["R1", "R1"]
    assert {n["name"] for n in raw["nets"]} == {n.name for n in netlist.nets}
    doc = d.to_json(include_pcb=False)
    assert doc["schema"] == "easyeda_monkey.design.a0"
    assert doc["schematic_hierarchy"]["schema"] == "easyeda_monkey.schematic_hierarchy.a0"
    assert "pnp" not in doc
    assert len(doc["sheets"]) == 3
    hierarchy = doc["schematic_hierarchy"]
    assert len(hierarchy["documents"]) == 3
    assert [link["sheet_symbol_uid"] for link in hierarchy["links"]] == ["a", "b"]
    assert graph.to_json() == doc["compiled_schematic_graph"]
    assert doc["indexes"]["net_to_components"]["GND"] == ["R1"]
    assert len(doc["indexes"]["component_id_to_nets"]) == 2
    assert json.loads(d.to_json_text(include_pcb=False)) == doc
    assert "indexes" not in d.to_json(False, include_pcb=False)
    raw["components"][0]["parameters"].clear()
    assert d.to_netlist_json()["components"][0]["parameters"]
    d.close()
    with pytest.raises(StaleDesignError):
        d.to_json(include_pcb=False)


def test_bad_connectivity_is_reported_without_approving_it(tmp_path):
    d = EasyEDADesign.from_file(fixture(tmp_path, fault="nc"))
    (diagnostic,) = d.netlist_diagnostics()
    assert diagnostic.code == "connectivity_not_compiled"
    assert "NC_CONNECTED" in diagnostic.message
    with pytest.raises(ValueError, match="NC_CONNECTED"):
        d.to_netlist_and_graph()


def test_json_output_is_exclusive_outside_source(tmp_path):
    path = fixture(tmp_path / "source")
    d = EasyEDADesign.from_file(path)
    dest = tmp_path / "out.json"
    d.save_json(dest, include_pcb=False, include_indexes=False, indent=4)
    text = dest.read_text()
    assert text == d.to_json_text(include_pcb=False, include_indexes=False, indent=4)
    assert text.endswith("\n")
    with pytest.raises(FileExistsError):
        d.save_json(dest, include_pcb=False)
    assert dest.read_text() == text
    alias = tmp_path / "link"
    alias.symlink_to(path.parent, target_is_directory=True)
    for folder in [path.parent, alias]:
        with pytest.raises(ValueError):
            d.save_json(folder / "leak.json", include_pcb=False)
    assert not (path.parent / "leak.json").exists()


def test_empty_design():
    d = EasyEDADesign()
    assert d.root_sheet_name == "Root"
    assert d.schematic_diagnostics() == []
    assert d.find_schematic_instances() == []
    with pytest.raises(ValueError, match="PCB"):
        d.to_pcb_svg()


def test_missing_block_evidence_stays_visible(tmp_path):
    path = fixture(tmp_path)
    (tmp_path / "instances.eins").unlink()
    design = EasyEDADesign.from_file(path)
    (finding,) = design.schematic_diagnostics()
    assert finding.code == "schematic_not_loaded"
    assert "Block lacks instance evidence" in finding.message
    with pytest.raises(ValueError):
        design.save_json(tmp_path.parent / (tmp_path.name + ".json"))
    assert not (tmp_path.parent / (tmp_path.name + ".json")).exists()
