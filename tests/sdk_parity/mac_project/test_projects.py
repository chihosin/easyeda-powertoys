"""Folder-project creation and detached candidate semantics."""

import json

import pytest
from easyeda_powertoys import EasyEDADesign, EasyEDAProject, EasyEDASchematic, Project


def test_detached_design_uses_identity():
    d = EasyEDADesign()
    first, second = EasyEDASchematic(), EasyEDASchematic()
    view = d.schematics
    assert d.add_schematic(first) is first
    assert d.add_schematic(second) is second
    assert list(view) == list(d.objects) == [first, second]
    assert not d.remove_schematic(EasyEDASchematic())
    assert d.remove_schematic(first)
    assert not d.remove_schematic(first)
    assert d.top_schematic is second


def test_metadata_lifecycle(tmp_path):
    project = EasyEDAProject.create("probe", tmp_path / "probe")
    project.set_path("app.names", ["a"])
    project.set_path("schematic.bus_aliases", {" B ": [" X ", 4, "Y", ""], "Z": 1})
    project.bus_aliases["B"].clear()
    assert project.bus_aliases == {"B": ["X", "Y"]}
    project.set_text_variable("ID №", 5)
    assert project.get_text_variable("ID №") == "5"
    assert project.remove_text_variable("ID №")
    assert not project.remove_text_variable("ID №")
    project.set_text_variable("V", "123")
    assert project.exact_source_text_variables() == (("V", "123"),)
    assert project.add_variant("v1").description is None
    project.add_variant("v2", "")
    project.add_variant("v3", "Remove")
    assert project.remove_variant("v3").description == "Remove"
    assert project.remove_variant("v3") is None
    assert project.rename_variant("v1", "v4")
    assert not project.rename_variant("unknown", "v1")
    assert project.get_variant("v4").name == "v4"
    assert project.get_variant("v1") is None
    before = project.to_json()
    with pytest.raises(ValueError):
        project.add_variant("v2")
    with pytest.raises(ValueError):
        project.rename_variant("unknown", "v2")
    with pytest.raises(TypeError):
        project.set_path("app.names.more", 4)
    with pytest.raises(ValueError):
        project.set_path("", 1)
    assert before == project.to_json()
    assert not (tmp_path / "probe").exists()
    files = project.write_project()
    reopened = EasyEDAProject.from_file(files.project_file)
    assert reopened.get_path("schematic.variants") == [
        {"name": "v4"},
        {"name": "v2", "description": ""},
    ]
    assert list(reopened.iter_variants()) == project.variants
    assert reopened.exact_source_text_variables() == (("V", "123"),)
    assert reopened.bus_aliases == project.bus_aliases


def test_saved_candidate_fork_and_copy(tmp_path):
    manifest = tmp_path / "source" / "probe.eprj3"
    manifest.parent.mkdir()
    original = b'\xef\xbb\xbf{ "profile": {"boards":{"b":{"uuid":"b","title":"B"}}}, "opaque": [ 1.20, 5 ] }\r\n'
    manifest.write_bytes(original)
    d = EasyEDADesign.from_file(manifest)
    d.project.set_text_variable("Mode", "test")
    d.project.add_variant("prod")
    fork = d.fork()
    assert fork.project.rename_variant("prod", "dev")
    assert d.project.get_variant("prod")
    assert fork.diff(d)
    assert d.preview()["status"] == "planned"
    with pytest.raises(ValueError):
        d.project.write_project(manifest.parent / "unsafe")
    with pytest.raises(ValueError):
        d.project.set_path("profile.boards", {})
    files = d.project.write_project(tmp_path / "copy")
    assert manifest.read_bytes() == original
    assert b'"opaque": [ 1.20, 5 ]' in files.project_file.read_bytes()
    assert EasyEDAProject.from_file(files.project_file).get_variant("prod")
    with pytest.raises(ValueError):
        d.project.write_project(tmp_path / "copy")
    manifest.write_text("{}")
    with pytest.raises(ValueError):
        d.project.write_project(tmp_path / "stale")
    assert not (tmp_path / "stale").exists()


@pytest.mark.parametrize("pcb_first", [True, False])
def test_new_documents(tmp_path, pcb_first):
    p = EasyEDAProject.create("demo", tmp_path / "dest")
    if pcb_first:
        board = p.add_pcb()
    sheet = p.add_schematic(
        sheet_name="Main",
        page_size="A3",
        company="AC",
        revision="A",
        date="2026",
        comments=["x", "", "y"],
    )
    if not pcb_first:
        board = p.add_pcb()
    assert p.pcb is board and p.schematic is sheet
    assert sheet.paper.size == "A3"
    assert sheet.title_block.comments == {1: "x", 3: "y"}
    files = p.write_project()
    assert files.project_file.name == "demo.eprj3"
    assert files.pcb_file.is_file() and files.schematic_file.is_file()
    assert not Project.read(files.project_file).duplicates
    d = EasyEDADesign.from_file(files.project_file)
    assert d.pcb.uuid == board.uuid
    assert d.top_schematic.uuid == sheet.uuid
    assert d.root_sheet_name == "Main"
    assert d.top_schematic.title_block == sheet.title_block
    assert d.top_schematic.title_block.company == "AC"
    assert d.top_schematic.title_block.rev == "A"
    assert d.top_schematic.title_block.date == "2026"
    assert len(d.schematic_instances()) == 1
    assert list(d.pcb.footprints) == []
    assert json.loads(files.project_file.read_bytes()) == p.to_json()


def test_board_clearances(tmp_path):
    p = EasyEDAProject.create("demo", tmp_path / "board")
    board = p.add_pcb()
    assert board.pad_to_mask_clearance == 0
    assert board.pad_to_paste_clearance == 0
    assert board.pad_to_paste_clearance_ratio == 0
    with pytest.raises(ValueError):
        p.add_pcb()
    loaded = EasyEDADesign.from_file(p.write_project().project_file)
    assert loaded.pcb.pad_to_mask_clearance == 0
    assert loaded.pcb.pad_to_paste_clearance_ratio == 0


def test_draft_recovery_and_title_edit(tmp_path):
    p = EasyEDAProject.create("draft", tmp_path / "out")
    board = p.add_pcb()
    first = p.add_schematic(sheet_name="A")
    before = p.digest
    with pytest.raises(FileExistsError):
        p.add_schematic(sheet_name="A")
    with pytest.raises(ValueError):
        p.add_schematic(sheet_name="../escape")
    assert before == p.digest
    branch = board.design.fork()
    second = p.add_schematic(sheet_name="B")
    assert [i.schematic for i in board.design.schematic_instances()] == [first, second]
    assert len(branch.schematic_instances()) == 1
    branch.assert_current()
    first.set_title("Rev", "D")
    with pytest.raises(ValueError):
        p.add_schematic(sheet_name="C")
    saved = p.write_project()
    d = EasyEDADesign.from_file(saved.project_file)
    assert d.top_schematic.title_block.rev == "D"
    assert len(d.schematics) == 2
    assert d.pcb.uuid == board.uuid


def test_draft_creation_errors_and_reserved_fields(tmp_path):
    with pytest.raises(ValueError):
        EasyEDAProject.create("../x", tmp_path / "x")
    with pytest.raises(ValueError):
        EasyEDAProject.create("", tmp_path / "x")
    p = EasyEDAProject.create("demo", tmp_path / "dest")
    for key in ("profile", "config", "format", "easyeda_monkey.boards"):
        with pytest.raises(ValueError):
            p.set_path(key, {})
    p.set_path("text_variables", False)
    with pytest.raises(TypeError):
        p.set_text_variable("value", "value")
    p.set_path("schematic.variants", "bad")
    with pytest.raises(TypeError):
        p.add_variant("demo")
    p.set_path("schematic.variants", [{"name": "A", "unknown": {"revision": 4}}])
    p.rename_variant("A", "B")
    assert p.get_path("schematic.variants")[0]["unknown"] == {"revision": 4}
    with pytest.raises(ValueError):
        p.set_path("meta.value", float("nan"))


def test_detached_navigation_and_native_constructor(tmp_path):
    root = EasyEDASchematic()
    d = EasyEDADesign(schematics=[root])
    (instance,) = d.schematic_instances()
    assert instance.schematic is root and instance.view is root
    assert instance.is_top_level and instance.sheet_name == "root"
    assert d.schematic_instances_for(root) == [instance]
    assert d.child_schematic_instances(instance) == []
    with pytest.raises(ValueError, match="native project"):
        d.refresh_netlist()
    p = EasyEDAProject.create("demo", tmp_path / "probe")
    board = p.add_pcb()
    files = p.write_project()
    assert EasyEDADesign(project_path=files.project_file).pcb.uuid == board.uuid
    assert EasyEDADesign(pcb_path=files.pcb_file).pcb.uuid == board.uuid
    with pytest.raises(ValueError):
        EasyEDADesign(project_path=files.project_file, schematics=[root])


def test_native_canvas_and_manifest(tmp_path):
    p = EasyEDAProject.create("demo", tmp_path / "out")
    p.add_pcb()
    p.set_text_variable("Note", "Trial ✓")
    files = p.write_project()
    manifest = files.project_file.read_bytes()
    assert manifest == json.dumps(p.to_json(), indent=2, ensure_ascii=False).encode()
    canvas = Project.read(files.project_file).board().pcb.of("CANVAS")[0].body
    assert canvas["gridType"] == canvas["multiGridType"] == "NONE"
    assert canvas["highlightValue"] == 0.5
    assert canvas["layerBrightness"] == "NORMAL"


def test_remove_restore_draft_by_identity(tmp_path):
    p = EasyEDAProject.create("demo", tmp_path / "dest")
    one = p.add_schematic(sheet_name="A")
    two = p.add_schematic(sheet_name="B")
    d = one.design
    copy = d.fork()
    assert not d.remove_schematic(copy.top_schematic)
    assert d.remove_schematic(one)
    assert one.title_block.title == "A"
    assert not d.remove_schematic(one)
    assert d.top_schematic is two
    three = p.add_schematic(sheet_name="C")
    assert d.add_schematic(one) is one
    assert list(d.schematics) == [two, three, one]
    assert one.design is d
    assert d.remove_schematic(two)
    out = p.write_project()
    loaded = EasyEDADesign.from_file(out.project_file)
    assert [s.uuid for s in loaded.schematics] == [three.uuid, one.uuid]
    assert not (out.project_dir / "sch/Schematic1/B.esch2").exists()
    assert len(copy.schematics) == 2
    with pytest.raises(ValueError):
        loaded.remove_schematic(loaded.top_schematic)


def test_detached_hierarchy():
    from easyeda_powertoys import SchSheet, SchSheetProperty

    top = EasyEDASchematic()
    child = EasyEDASchematic()
    top.uuid = "root"
    top.sub_schematics["child"] = child
    for n in ["a", "b"]:
        top.sheets.append(
            SchSheet(
                uuid=n,
                properties=[
                    SchSheetProperty("Sheetfile", "child"),
                    SchSheetProperty("Sheetname", n),
                ],
            )
        )
    d = EasyEDADesign(schematics=[top, child])
    root, a, b = d.schematic_instances()
    assert a.schematic is b.schematic is child
    assert d.child_schematic_instances(root) == [a, b]
    assert d.parent_schematic_instance("/root/b") == root
    assert d.find_schematic_instances(sheet_name="a") == [a]


def test_typed_and_exact_variables(tmp_path):
    p = EasyEDAProject.create("demo", tmp_path / "dest")
    p.set_text_variable("", "empty key")
    assert p.get_text_variable("") == "empty key"
    with pytest.raises(ValueError):
        p.exact_source_text_variables()
    assert p.remove_text_variable("")
    p.set_path("text_variables", {"v": 42})
    assert p.get_text_variable("v") == "42"
    with pytest.raises(TypeError):
        p.exact_source_text_variables()


def test_renamed_draft_board_and_metadata_isolation(tmp_path):
    p = EasyEDAProject.create("demo", tmp_path / "draft")
    b = p.add_pcb()
    assert b.set_property_value("title", "Carrier")
    with pytest.raises(ValueError):
        p.add_variant("A")
    files = p.write_project()
    assert files.pcb_file == files.project_dir / "pcb/Carrier.epcb2"
    assert files.pcb_file.exists()
    d = EasyEDADesign.from_file(files.project_file)
    assert d.pcb.uuid == b.uuid and d.pcb_path == files.pcb_file
    d.project.add_variant("A")
    with pytest.raises(ValueError):
        d.pcb.set_property_value("title", "Other")
