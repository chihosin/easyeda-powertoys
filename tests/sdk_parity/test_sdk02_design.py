import json
from pathlib import Path

import pytest
from easyeda_powertoys import EasyEDADesign, EasyEDAProject, StaleDesignError


def manifest(root: Path, boards, pcbs, pages=()):
    data = {
        "boards": {b: {"uuid": b, "title": "same"} for b in boards},
        "pcbs": {p: {"uuid": p, "board": b} for p, b in pcbs},
        "schematics": {},
        "sheets": {},
    }

    def doc(name, ext, kind):
        (root / (name + ext)).write_text(
            '{"type":"DOCHEAD"}||' + json.dumps({"uuid": name, "docType": kind}) + "|"
        )

    for p, _ in pcbs:
        doc(p, ".epcb2", "PCB")
    for i, (p, b) in enumerate(pages):
        data["schematics"][b + "s"] = {"uuid": b + "s", "board": b}
        data["sheets"][p] = {
            "uuid": p,
            "title": p,
            "schematic_uuid": b + "s",
            "zIndex": i,
        }
        doc(b + "s", ".ecfg", "SCH")
        doc(p, ".esch2", "SCH_PAGE")
    path = root / "demo.eprj3"
    path.write_text(json.dumps({"profile": data}))
    return path


def test_identity_snapshot_and_stale_fork(tmp_path):
    path = manifest(tmp_path, ["a"], [("p", "a")], [("s", "a")])
    d = EasyEDADesign.from_file(path)
    assert d.pcb is d.pcb and d.pcb.uuid == "p"
    assert d.project_path == path and d.pcb_path == tmp_path / "p.epcb2"
    assert d.top_schematic is d.schematics[0] and d.top_schematic.uuid == "s"
    assert d.objects.to_list() == [d.project, d.top_schematic, d.pcb]
    assert d.objects.first(EasyEDAProject) is d.project
    assert list(d.iter_objects(include_pcb=False)) == [d.project, d.top_schematic]
    assert d.pcb.source.line == 1 and d.pcb.source.path == d.pcb_path
    assert d.version == d.project.digest
    b = d.fork()
    assert b.project.source is not d.project.source
    assert b.pcb.source == d.pcb.source and b.pcb is not d.pcb
    b.project.source.board().pcb.atoms[0].body["opaque"] = 42
    assert "opaque" not in d.project.source.board().pcb.atoms[0].body
    (tmp_path / "extra").write_text("new")
    assert d.pcb.uuid == "p"
    with pytest.raises(StaleDesignError):
        d.fork()
    assert EasyEDADesign.from_file(path).version != d.version


def test_board_and_pcb_selection_are_independent(tmp_path):
    path = manifest(tmp_path, ["a", "b"], [("p", "a"), ("q", "b"), ("r", "b")])
    with pytest.raises(ValueError, match="board"):
        EasyEDADesign.from_file(path)
    with pytest.raises(ValueError, match="PCB"):
        EasyEDADesign.from_file(path, board="b")
    d = EasyEDADesign.from_file(path, board="b", pcb="r")
    assert d.pcb.uuid == "r" and d.top_schematic is None
    assert (
        EasyEDADesign.from_file(tmp_path / "r.epcb2", board="b", pcb="r").pcb.uuid
        == "r"
    )
    for board, pcb in [("b", "p"), ("a", "p"), ("b", "q"), ("missing", "r")]:
        with pytest.raises(ValueError):
            EasyEDADesign.from_file(tmp_path / "r.epcb2", board=board, pcb=pcb)


def test_only_schematic_and_empty_design(tmp_path):
    d = EasyEDADesign.from_file(manifest(tmp_path, ["a"], [], [("z", "a"), ("f", "a")]))
    assert d.pcb is None and d.pcb_path is None
    assert [s.uuid for s in d.iter_schematics()] == ["z", "f"]
    assert d.top_schematic.source.path == tmp_path / "z.esch2"
    empty = EasyEDADesign()
    assert empty.pcb is empty.top_schematic is None and not empty.objects


def test_foreign_sheet_target_and_broken_parent(tmp_path):
    path = manifest(tmp_path, ["a", "b"], [], [("s", "a")])
    with pytest.raises(ValueError):
        EasyEDADesign.from_file(tmp_path / "s.esch2", board="b")
    data = json.loads(path.read_bytes())
    data["profile"]["sheets"]["s"]["schematic_uuid"] = "missing"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        EasyEDADesign.from_file(path, board="a")
