import json

import pytest
from easyeda_powertoys import EasyEDADesign, EasyEDAProject, StaleDesignError


def project(folder, names):
    profile = {"boards": {}, "pcbs": {}}
    for name in names:
        uid = name + "pcb"
        profile["boards"][name] = {"uuid": name, "title": name}
        profile["pcbs"][uid] = {"uuid": uid, "board": name}
        (folder / f"{name}.epcb2").write_text(
            '{"type":"DOCHEAD"}||'
            + json.dumps({"docType": "PCB", "uuid": uid})
            + '|\n{"type":"NET","id":"[\\"NET\\",\\"GND\\"]"}||{"locked":true}|\n'
        )
    path = folder / "demo.eprj3"
    path.write_text(json.dumps({"profile": profile}))
    return EasyEDAProject.from_file(path)


def test_single_project_links_and_detached_settings(tmp_path):
    p = project(tmp_path, ["a"])
    assert p.pcb.project is p and p.schematic is None
    nets = p.net_settings
    nets["GND"]["locked"] = False
    assert p.net_settings["GND"]["locked"]
    old = p.pcb.design
    d = EasyEDADesign(p)
    assert d.project.pcb is d.pcb and p.pcb is old.pcb
    assert d.pcb is not old.pcb
    child = d.fork()
    assert child.project.pcb is child.pcb and child.pcb is not d.pcb
    old.close()
    with pytest.raises(StaleDesignError):
        _ = p.pcb
    assert d.project.pcb is d.pcb


def test_bound_selection_does_not_leak(tmp_path):
    p = project(tmp_path, ["a", "b"])
    with pytest.raises(ValueError, match="board"):
        _ = p.pcb
    a = EasyEDADesign(p, board="a")
    b = EasyEDADesign(p, board="b")
    assert a.project.pcb.uuid == "apcb" and b.project.pcb.uuid == "bpcb"
    assert a.project.pcb.design is a and b.project.pcb.design is b
