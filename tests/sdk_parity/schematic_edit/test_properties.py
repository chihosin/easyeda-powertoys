from pathlib import Path
from runpy import run_path

import pytest
from easyeda_powertoys import EasyEDADesign, Project
from easyeda_powertoys.schematic import Schematic
from easyeda_powertoys.schematic_graph import connection_key
from easyeda_powertoys.transaction import publish_copy

fixtures = run_path(str(Path(__file__).parents[2] / "test_schematic.py"))
fixture = fixtures["fixture"]
sample = run_path(str(Path(__file__).parents[2] / "test_linked.py"))["sample"]


def test_one_placement_value_visibility_and_refresh(tmp_path):
    src = fixture(tmp_path / "src")
    design = EasyEDADesign.from_file(src)
    original = design.to_netlist()
    _root, left, right = design.schematic_instances()
    symbol = left.view.symbols[0]
    with pytest.raises(ValueError, match="instance"):
        left.schematic.symbols[0].set_property_value("Value", "cross")
    assert not symbol.set_property_value("Review", "x")
    assert symbol.set_property_value("Value", "2k")
    symbol.set_property_visible("Value", True)
    assert symbol.value == "2k"
    assert not symbol.get_property_object("Value").hide
    assert left.view.symbols[0].value == "2k"
    assert (
        right.view.symbols[0].value == "B1" and left.schematic.symbols[0].value == "1k"
    )
    assert [c.value for c in original.components] == ["A1", "B1"]
    assert [c.value for c in design.to_netlist().components] == ["2k", "B1"]
    assert [c.value for c in design.refresh_netlist().components] == ["2k", "B1"]
    (action,) = design.preview()["schematic_actions"]
    assert action["instance"] == left.sheet_instance_path and action["set"] == {
        "value": "2k",
        "valueVisible": True,
    }
    assert set(design.updates()) == {"instances.eins"}
    dst = publish_copy(
        src, tmp_path / "copy", design.version, design.updates(), Project.read
    )
    candidate = EasyEDADesign.from_file(dst)
    assert candidate.schematic_instances()[1].view.symbols[0].value == "2k"
    assert connection_key(Schematic(Project.read(src)).graph()) == connection_key(
        Schematic(Project.read(dst)).graph()
    )
    assert (
        EasyEDADesign.from_file(src).schematic_instances()[1].view.symbols[0].value
        == "A1"
    )


def test_repeated_edits_fork_revert_and_sheet_properties(tmp_path):
    d = EasyEDADesign.from_file(fixture(tmp_path))
    root, left, right = d.schematic_instances()
    sym = left.view.symbols[0]
    prop = sym.upsert_property("Review", "pending")
    prop.value = "approved"
    sym.get_property_object("Review").hide = False
    assert sym.get_property("Review") == "approved"
    copy = d.fork()
    assert copy.schematic_instances()[1].view.symbols[0].remove_property("Review")
    assert copy.updates() == {}
    assert not sym.remove_property("absent")
    assert not right.view.symbols[0].get_property("Review")
    assert sym.remove_property("Review")
    assert d.updates() == {}
    sheet = root.view.sheets[0]
    assert sheet.set_property_value("Note", "A", create=True)
    assert root.view.sheets[0].get_property("Note") == "A"
    assert root.view.sheets[1].get_property("Note") is None
    with pytest.raises(ValueError, match="protected"):
        sheet.set_property_value("Sheetfile", "other")
    assert set(d.updates()) == {"root.esch2"}


def test_title_variables_visible_resolution_and_atomic_rejection(tmp_path):
    d = EasyEDADesign.from_file(fixture(tmp_path))
    root = d.top_schematic
    root.set_variables({"Label": "${Build}", "Build": "V2"}, titles={"Title": "new"})
    assert root.variables()["definitions"]["Title"]["value"] == "new"
    assert root.variables()["texts"][0]["resolved"] == "V2 ${Unknown}"
    before = d.updates()
    with pytest.raises(ValueError, match="title"):
        root.set_variables({"Build": "bad"}, titles={"unknown": "bad"})
    assert d.updates() == before
    root.set_title("Title", "Root")
    root.set_variable("Label", "Demo")
    assert root.remove_variable("Build")
    assert d.updates() == {}


@pytest.mark.parametrize(
    "name", ["add_symbol", "remove_symbol", "add_wire", "remove_wire"]
)
def test_topology_without_proof_is_rejected(tmp_path, name):
    d = EasyEDADesign.from_file(fixture(tmp_path))
    with pytest.raises(NotImplementedError, match="topology"):
        getattr(d.top_schematic, name)("anything")
    assert d.updates() == {}


def test_low_level_expected_none_requires_a_saved_attribute(tmp_path):
    source = Project.read(fixture(tmp_path))
    edit = Schematic(source).edit(expected_digest=source.digest)
    with pytest.raises(ValueError, match="Stale"):
        edit.properties(
            ["R1"],
            instance=fixtures["FIRST"],
            values={"new": "x"},
            expected={"new": None},
        )
    assert edit.updates() == {}


def test_linked_guard_and_atomic_staging(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    p = sample(source)
    d = EasyEDADesign.from_file(p.manifest)
    with pytest.raises(ValueError, match="instance"):
        d.linked_properties(
            "R1",
            instance="s_$other",
            expected_digest=d.version,
            set_props={"Note": "new"},
        )
    plan = d.linked_properties(
        "R1", instance="s_$a", expected_digest=d.version, set_props={"Note": "new"}
    )
    assert plan.preview()["components"] == {"R1": "stable"}
    assert set(plan.updates()) == {"page.esch2", "pcb.epcb2"}

    def fail(path):
        assert b'"new"' in (path.parent / "page.esch2").read_bytes()
        assert b'"new"' in (path.parent / "pcb.epcb2").read_bytes()
        raise ValueError("staged failure")

    with pytest.raises(ValueError, match="staged failure"):
        publish_copy(p.manifest, tmp_path / "output", d.version, plan.updates(), fail)
    assert not (tmp_path / "output").exists() and d.updates() == {}


def test_linked_conflicting_values_fail_before_patch(tmp_path):
    p = sample(tmp_path)
    page = tmp_path / "page.esch2"
    page.write_bytes(page.read_bytes().replace(b'"old"', b'"other"'))
    d = EasyEDADesign.from_file(p.manifest)
    with pytest.raises(ValueError, match="conflict"):
        d.linked_properties(
            ["R1"], expected_digest=d.version, set_props={"Note": "merge"}
        )
    assert d.updates() == {}


def test_property_handle_updates_in_place_and_detaches_after_delete(tmp_path):
    d = EasyEDADesign.from_file(fixture(tmp_path))
    sym = d.schematic_instances()[1].view.symbols[0]
    p = sym.upsert_property("Review", "one")
    p.value = "two"
    assert p.value == "two" and p is sym.get_property_object("Review")
    p.hide = False
    assert not p.hide
    sym.remove_property("Review")
    with pytest.raises(ValueError, match="Detached"):
        p.value = "late"


def test_overlay_inherits_without_mutating_its_template(tmp_path):
    src = fixture(tmp_path)
    path = tmp_path / "child.esch2"
    header, body = path.read_text().split("\n", 1)
    path.write_text(header + "\n" + fixtures["attr"]("r", "Note", "template") + body)
    d = EasyEDADesign.from_file(src)
    root, left, right = d.schematic_instances()
    a = left.view.symbols[0]
    with pytest.raises(ValueError, match="inherited"):
        a.remove_property("Note")
    a.set_property_value("Note", "left")
    assert set(d.updates()) == {"instances.eins"}
    assert left.schematic.symbols[0].get_property("Note") == "template"
    assert right.view.symbols[0].get_property("Note") == "template"
    assert (
        a.get_property_object("Note").source.document_uuid == left.sheet_instance_path
    )
    with pytest.raises(ValueError, match="inherited"):
        a.remove_property("Note")
    a.set_property_value("Note", "template")
    assert d.updates() == {}
    assert not root.view.remove_variable("Project Name")


def test_linked_wrong_board_or_reused_scope_is_rejected(tmp_path):
    d = EasyEDADesign.from_file(sample(tmp_path).manifest)
    plan = d.linked_properties(
        "R1", expected_digest=d.version, set_props={"Note": "new"}
    )
    with pytest.raises(ValueError, match="PCB"):
        plan.verify(d.project.source, {"pcb": "wrong", "board": "Board"})
    with pytest.raises(ValueError, match="instance"):
        d.linked_properties(
            "R1", instance="", expected_digest=d.version, set_props={"Note": "new"}
        )


def test_schematic_only_design_and_sibling_candidate_diff(tmp_path):
    import json

    src = fixture(tmp_path)
    data = json.loads(src.read_text())
    data["profile"]["pcbs"] = {}
    src.write_text(json.dumps(data))
    (tmp_path / "board.epcb2").unlink()
    d = EasyEDADesign.from_file(src)
    copy = d.fork()
    sym = copy.schematic_instances()[1].view.symbols[0]
    sym.upsert_property("Review", "candidate")
    assert copy.diff(d)[0]["after"]["instance"] == fixtures["FIRST"]
    assert d.updates() == {}
    assert copy.get_net("GND").name == "GND"


def test_single_side_property_preview_warns_about_native_import(tmp_path):
    d = EasyEDADesign.from_file(fixture(tmp_path))
    s = d.schematic_instances()[1].view.symbols[0]
    s.upsert_property("SDK_Trial", "SchematicOnly")
    assert d.preview()["warnings"] == ["PCB_PROPERTIES_NOT_UPDATED"]
    s.remove_property("SDK_Trial")
    assert not d.preview().get("warnings")
