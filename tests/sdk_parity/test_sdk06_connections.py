"""Join a reused sheet and two physical placements carrying the same reference."""

import json
from pathlib import Path
from runpy import run_path

import pytest
from easyeda_powertoys import EasyEDADesign, NetlistError
from easyeda_powertoys.eprj3 import compact

_samples = run_path(str(Path(__file__).parents[1] / "test_schematic.py"))


def project(root, *, change=None, schematic_only=False):
    path = _samples["fixture"](root, fault="alias")
    board = root / "board.epcb2"
    if schematic_only:
        profile = json.loads(path.read_text())
        profile["profile"].pop("pcbs")
        board.unlink()
        path.write_text(compact(profile))
        return EasyEDADesign.from_file(path)
    line = _samples["line"]
    records = []
    for row in board.read_text().splitlines():
        h, b = row[:-1].split("||", 1)
        head, body = json.loads(h), json.loads(b)
        kind, key = head["type"], head["id"]
        if kind == "COMPONENT":
            body.update(layerId=1, x=0, y=0)
            if change == "duplicate" and key == "B":
                body["attrs"]["Unique ID"] = "A"
            if change == "orphan" and key == "B":
                body["attrs"]["Unique ID"] = "C"
            records.append(
                line(
                    "PAD_NET",
                    compact(["PAD_NET", key, "", "mount"]),
                    padNet="A" if change == "anonymous" else "",
                )
            )
        if kind == "PAD_NET":
            _, owner, number, local = json.loads(key)
            if change == "missing" and owner == "A" and local == "b":
                continue
            if owner == "A" and number == "1":
                body["padNet"] = "ALIAS"
                if change == "split" and local == "b":
                    body["padNet"] = "A"
                if change == "short":
                    body["padNet"] = "B"
                if change == "empty":
                    body["padNet"] = ""
                if change == "unrelated":
                    body["padNet"] = "WRONG"
            if change == "nc" and number == "3":
                body["padNet"] = "GND"
        if kind == "PAD":
            body.update(
                centerX=0,
                centerY=0,
                layerId=1,
                plated=True,
                padAngle=0,
                hole=None,
                specialPad=[],
                defaultPad={"padType": "RECT", "width": 10, "height": 10},
            )
        if kind == "DOCHEAD" and body["docType"] == "FOOTPRINT":
            for name in ("A", "ALIAS", "B", "GND", "WRONG"):
                records.append(line("NET", compact(["NET", name])))
            for typ in ("LINE", "ARC"):
                records.append(
                    line(
                        typ,
                        typ,
                        netName="ALIAS",
                        startX=0,
                        startY=0,
                        endX=20,
                        endY=0,
                        angle=90,
                        layerId=1,
                        width=2,
                    )
                )
            records.append(
                line(
                    "VIA",
                    "v",
                    netName="ALIAS",
                    viaType="NORMAL",
                    centerX=0,
                    centerY=0,
                    viaDiameter=10,
                    holeDiameter=5,
                )
            )
        records.append(line(kind, key, **body))
    records.append(
        line(
            "PAD",
            "mount",
            num="",
            layerId=12,
            centerX=20,
            centerY=0,
            plated=False,
            padAngle=0,
            specialPad=[],
            hole={"holeType": "ROUND", "width": 10, "height": 10},
            defaultPad={"padType": "ELLIPSE", "width": 10, "height": 10},
        )
    )
    board.write_text("".join(records))
    return EasyEDADesign.from_file(path)


def test_links_use_source_identity_and_return_actual_objects(tmp_path):
    d = project(tmp_path)
    links = d.connections()
    assert len(links) == 6
    left, right = d.pcb.footprints
    (link,) = [row for row in links if row.net.name == "A"]
    assert link.component is d.to_netlist().components[0]
    assert link.net is d.get_net("A")
    assert link.terminal is link.net.terminals[0]
    assert link.footprint is left
    assert link.occurrence.sheet_instance_path == _samples["FIRST"]
    assert link.schematic is d.schematic_instances()[1].view
    assert link.schematic.symbols[0].value == "A1"
    assert link.pcb_net_name == "ALIAS"
    assert [p.local_id for p in link.pads] == ["a", "b"]
    assert link.pads[0] is left.pads[0] and link.pads[1] is left.pads[1]
    assert len(link.routes) == 3
    assert set(map(id, link.routes)) == {
        id(d.pcb.segments[0]),
        id(d.pcb.arcs[0]),
        id(d.pcb.vias[0]),
    }
    assert next(row.footprint for row in links if row.net.name == "B") is right
    assert [r.terminal.pin for r in links if r.terminal.nc] == ["3", "3"]
    assert all(not r.routes and not r.pcb_net_name for r in links if r.terminal.nc)
    assert all(p.number for r in links for p in r.pads)
    assert d.connections()[0].occurrence is links[0].occurrence


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("split", "SPLIT_NET"),
        ("short", "SHORTED_NET"),
        ("nc", "NC_CONNECTED"),
        ("empty", "MISSING_NET"),
        ("unrelated", "NET_MISMATCH"),
        ("anonymous", "ANONYMOUS_PAD_NET"),
        ("duplicate", "DUPLICATE_FOOTPRINT"),
        ("orphan", "MISSING_COMPONENT"),
        ("missing", "MISSING_PAD_NET"),
    ],
)
def test_broken_source_binding_is_not_a_partial_success(tmp_path, change, code):
    d = project(tmp_path, change=change)
    with pytest.raises(NetlistError) as failure:
        d.connections()
    assert failure.value.code == code
    assert "board.epcb2" in str(failure.value)


def test_schematic_only_has_explicit_unbound_rows(tmp_path):
    d = project(tmp_path, schematic_only=True)
    rows = d.connections()
    assert len(rows) == 6
    assert all(
        r.footprint is None and not r.pads and not r.routes and r.pcb_net_name is None
        for r in rows
    )


def test_mutated_terminal_cannot_silently_join_to_another_instance(tmp_path):
    d = project(tmp_path)
    t = d.get_net("A").terminals[0]
    t.component_id = "B"
    with pytest.raises(NetlistError) as failure:
        d.connections()
    assert failure.value.code == "TERMINAL_MISMATCH"
    d.refresh_netlist()
    assert len(d.connections()) == 6


def test_modified_pin_number_does_not_override_source_pin(tmp_path):
    d = project(tmp_path, schematic_only=True)
    d.get_net("A").terminals[0].pin = "3"
    with pytest.raises(NetlistError) as failure:
        d.connections()
    assert failure.value.code == "TERMINAL_MISMATCH"


def test_pad_belongs_to_one_candidate(tmp_path):
    d = project(tmp_path)
    baseline = d.connections()
    candidate = d.fork()
    candidate.pcb.footprints[0].pads[0] = d.pcb.footprints[0].pads[0]
    with pytest.raises(NetlistError) as failure:
        candidate.connections()
    assert failure.value.code == "PAD_MISMATCH"
    assert d.connections() == baseline


def test_missing_placement_requires_explicit_exclusion(tmp_path):
    d = project(tmp_path)
    board = tmp_path / "board.epcb2"
    rows = []
    for line in board.read_text().splitlines():
        h, b = line[:-1].split("||", 1)
        head, body = json.loads(h), json.loads(b)
        if head["type"] == "COMPONENT" and head["id"] == "B":
            continue
        if head["type"] == "PAD_NET" and json.loads(head["id"])[1] == "B":
            continue
        if body.get("parentId") == "B":
            continue
        rows.append(line)
    board.write_text("\n".join(rows) + "\n")
    with pytest.raises(NetlistError) as failure:
        EasyEDADesign.from_file(d.project_path).connections()
    assert failure.value.code == "MISSING_FOOTPRINT"
    with (tmp_path / "instances.eins").open("a") as overlay:
        overlay.write(_samples["attr"]("r", "Convert to PCB", "no"))
    links = EasyEDADesign.from_file(d.project_path).connections()
    assert len(links) == 6
    for link in links:
        if link.terminal.component_id == "B":
            assert (
                not link.component.on_board
                and link.footprint is None
                and link.pads == ()
            )
        else:
            assert link.component.on_board and link.footprint is not None and link.pads
