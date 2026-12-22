"""Design reports reflect the selected sheet occurrence and candidate catalog."""

import json

from easyeda_powertoys import EasyEDADesign, EasyEDANet, EasyEDAProject
from easyeda_powertoys.netlist import EasyEDANetClass


def test_sheet_metadata_follows_frame_edits(tmp_path):
    p = EasyEDAProject.create("Probe", tmp_path / "project")
    sheet = p.add_schematic(sheet_name="Main", company="Fab", revision="A", date="2026")
    (first,) = sheet.design.to_netlist().design_metadata.sheets
    assert (first.title, first.company, first.revision, first.date) == (
        "Main",
        "Fab",
        "A",
        "2026",
    )
    sheet.set_title("Title", "Radio")
    changed = sheet.design.to_json()["sheets"][0]
    assert changed["title"] == "Radio"
    assert changed["revision"] == "A"
    assert first.title == "Main"
    loaded = EasyEDADesign.from_file(p.write_project().project_file)
    assert loaded.to_netlist_json()["design"]["sheets"][0]["title"] == "Radio"


def test_save_json_includes_catalog_and_real_graph_options(tmp_path):
    p = EasyEDAProject.create("Probe", None)
    p.add_variant("A", "Test")
    p.add_variant("B")
    d = p.add_schematic().design
    output = tmp_path / "out.json"
    d.save_json(output, include_pcb=False, include_indexes=False)
    doc = json.loads(output.read_text())
    assert doc["variants"] == [{"name": "A", "description": "Test"}, {"name": "B"}]
    assert doc["options"] == doc["compiled_schematic_graph"]["settings"]
    assert "pnp" not in doc and "indexes" not in doc
    assert p.rename_variant("B", "C")
    assert d.to_json()["variants"][1] == {"name": "C"}
    assert doc["variants"][1] == {"name": "B"}


def test_design_class_index_only_includes_assigned_networks():
    d = EasyEDAProject.create("Probe", None).add_schematic().design
    n = d.to_netlist()
    n.net_classes.append(EasyEDANetClass("power"))
    n.nets.extend([EasyEDANet("vcc", net_class="power"), EasyEDANet("signal")])
    doc = d.to_json()
    assert doc["net_name_to_classes"] == {"vcc": ["power"]}
    assert doc["net_classes"][0]["nets"] == ["vcc"]
    assert "net_name_to_classes" not in d.to_netlist_json()
