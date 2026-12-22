import pytest
from easyeda_powertoys import EasyEDADesign
from test_pcb import board


def test_source_context(tmp_path):
    p = board(tmp_path / "seed")
    d = EasyEDADesign.from_file(p.manifest)
    pcb = d.pcb
    assert pcb.project is d.project
    assert pcb.source_sha256 == p.files["b.epcb2"]
    report = pcb.source_inventory("objects")
    assert report["pcb"] == "P" and report["sha256"] == pcb.source_sha256
    assert len(report["objects"]) == len(p.board().pcb.atoms)
    assert sum(pcb.source_inventory()["counts"].values()) == len(report["objects"])
    assert "body" not in report["objects"][-1]
    assert pcb.source_inventory("debug")["objects"][-1]["body"]
    with pytest.raises(ValueError):
        pcb.source_inventory("raw")
    with pytest.raises(ValueError):
        pcb.to_svg(profile="unknown")
