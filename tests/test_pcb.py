"""Synthetic Pro board data. Exercise the SDK against a saved folder."""

import math
from types import SimpleNamespace

import pytest
from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import compact
from easyeda_powertoys.pcb import PCB


def row(kind, uid, **body):
    header = {"type": kind}
    if uid is not None:
        header["id"] = compact([kind, *uid]) if isinstance(uid, tuple) else uid
    return compact(header) + "||" + compact(body) + "|\r\n"


def board(root, *records):
    root.mkdir()
    path = root / "seed.eprj3"
    path.write_text(
        compact(
            {
                "profile": {
                    "boards": {"B": {"title": "A", "uuid": "B"}},
                    "pcbs": {"P": {"uuid": "P", "board": "B"}},
                }
            }
        )
    )
    text = row("DOCHEAD", None, uuid="F", docType="FOOTPRINT")
    for i in (1, 2):
        text += row(
            "PAD",
            f"p{i}",
            layerId=12,
            num="A",
            centerX=-10 * i,
            centerY=30,
            padAngle=0,
            specialPad=[],
            plated=True,
            padOffsetX=0,
            padOffsetY=0,
            relativeAngle=0,
            hole={"holeType": "SLOT", "width": 4, "height": 10},
            defaultPad={"padType": "RECT", "width": 10, "height": 12},
            topSolderExpansion=0,
            bottomSolderExpansion=0,
        )
    text += row("DOCHEAD", None, uuid="P", docType="PCB")
    text += row("CANVAS", "CANVAS", originX=250, originY=-600, unit="mm")
    for i in range(1, 5):
        text += row(
            "LAYER", (i,), layerType="TEST", layerName=f"L{i}", use=True, locked=False
        )
    for net in ("D+", "D-"):
        text += row(
            "NET",
            (net,),
            differentialName="USB",
            isPositiveNet=net == "D+",
            equalLengthGroupName="group",
        )
    text += row("COMPONENT", "o", layerId=2, x=-50, y=80, angle=90, locked=False)
    for key, value in (("Footprint", "F"), ("Designator", "U1"), ("Note", "keep")):
        text += row(
            "ATTR",
            "o" + key,
            parentId="o",
            key=key,
            value=value,
            valueVisible=key == "Designator",
            keyVisible=False,
            locked=False,
            x=-50,
            y=80,
            layerId=4,
            mirror=True,
            angle=90,
            groupId="",
            unknown={"raw": "||"},
        )
    for pad in ["p1", "p2"]:
        text += row("PAD_NET", ("o", "A", pad), padNet="D+")
    text += row("FUTURE", "future", label="opaque")
    (root / "b.epcb2").write_bytes((text + "".join(records)).encode())
    return Project.read(path)


def test_source_and_transforms(tmp_path):
    from easyeda_powertoys.design import Design

    p = board(tmp_path / "src")
    view = PCB(p)
    result = view.inspect(refs=["u1"], nets=["D+"], layers=[2])
    (fp,) = result["footprints"]
    assert result["canvas"]["originX"] == 250 and result["is_dirty"] is None
    assert fp["side"] == "bottom" and fp["x_mm"] == pytest.approx(-1.27)
    assert fp["y_mm"] == pytest.approx(-2.032)
    assert [(z["pad"], z["pin"], z["net"]) for z in fp["pads"]] == [
        ("p1", "A", "D+"),
        ("p2", "A", "D+"),
    ]
    assert fp["pads"][0]["x_mm"] == pytest.approx(-0.508)
    assert fp["pads"][0]["y_mm"] == pytest.approx(-1.778)
    assert fp["pads"][0]["hole"]["bounds_mm"] == pytest.approx(
        [-0.635, -1.8288, -0.381, -1.7272]
    )
    assert fp["pads"][1]["source"]["line"] != fp["pads"][0]["source"]["line"]
    assert view.inspect(nets=["D-"])["footprint_count"] == 0
    for bad in ({"refs": ["U2"]}, {"nets": ["wrong"]}, {"layers": [9]}):
        with pytest.raises(ValueError):
            view.inspect(**bad)
    d = Design(p.streams["b.epcb2"].documents())
    before = d.pads()
    for side in (3, 4):
        d.flip("U1", movable=["U1"])
        text = d.attrs["o"]["Designator"]
        assert text["mirror"] is (side == 4) and text["layerId"] == side
    for left, right in zip(before, d.pads(), strict=True):
        assert left.center == pytest.approx(right.center)
        assert left.hole.symmetric_difference(right.hole).area == pytest.approx(0)
    with pytest.raises(ValueError):
        d.pad("U1", "A")


def test_edit_saved_bytes_and_stale_source(tmp_path, monkeypatch):
    p = board(tmp_path / "src")
    view = PCB(p)
    edit = view.place_silk(
        ["U1"], expected_digest=p.digest, offset_mm=(-0.254, 0.254), angle=45
    )
    assert edit.preview()["actions"][0]["expected"] == {"x": -50, "y": 80, "angle": 90}
    assert edit.preview()["actions"][0]["value"] == {"x": -60, "y": 70, "angle": 45}
    changes = edit.updates()
    before = (p.manifest.parent / "b.epcb2").read_bytes()
    assert (
        len(
            [
                1
                for x, y in zip(
                    before.splitlines(), changes["b.epcb2"].splitlines(), strict=True
                )
                if x != y
            ]
        )
        == 1
    )
    client = SimpleNamespace(
        doctor=lambda **kw: {
            "mode": "HALF_OFFLINE",
            "bridge": {"connected": True, "versionMatch": True},
        }
    )
    monkeypatch.setattr("easyeda_powertoys.native.validate_source", lambda *args: None)
    path = edit.write_copy(tmp_path / "out", client=client)
    after = PCB(Project.read(path)).inspect()["footprints"][0]["properties"][
        "Designator"
    ]
    assert after["mirror"] and after["layer"] == 4 and after["angle_deg"] == 45
    assert (p.manifest.parent / "b.epcb2").read_bytes() == before
    with pytest.raises(ValueError):
        edit.write_copy(tmp_path / "out", client=client)
    (p.manifest.parent / "b.epcb2").write_bytes(before + b"\n")
    with pytest.raises(ValueError):
        edit.write_copy(tmp_path / "stale", client=client)
    assert not (tmp_path / "stale").exists()


def test_property_scopes_and_idempotence(tmp_path):
    p = board(tmp_path / "src")
    view = PCB(p)
    props = {"set_props": {"extra": "new"}, "delete": ["Note"], "show": ["extra"]}
    edit = view.props(
        ["U1"],
        expected_digest=p.digest,
        expected={"Note": "keep", "extra": None},
        **props,
    )
    assert len(edit.preview()["actions"]) == 2
    raw = edit.updates()["b.epcb2"]
    assert b'"key":"Note"' not in raw and b'"key":"extra"' in raw
    assert view.place_silk(["U1"], expected_digest=p.digest).updates() == {}
    for changes in (
        {"set_props": {"Device": "X"}},
        {"delete": ["Designator"]},
        {"hide": ["Note"], "show": ["Note"]},
        {"delete": ["Note"], "expected": {"Note": "wrong"}},
        {"set_props": {"a": "x"}, "delete": ["a"]},
    ):
        with pytest.raises(ValueError):
            view.props(["U1"], expected_digest=p.digest, **changes)
    for args in ({"offset_mm": (math.inf, 0)}, {"angle": float("nan")}):
        with pytest.raises(ValueError):
            view.place_silk(["U1"], expected_digest=p.digest, **args)
    (p.manifest.parent / "b.epcb2").write_bytes(raw)
    new = Project.read(p.manifest)
    assert (
        PCB(new)
        .props(["U1"], expected_digest=new.digest, set_props={"extra": "new"})
        .updates()
        == {}
    )


@pytest.mark.parametrize("key", ["COMPONENT", "ATTR", "LAYER"])
def test_locked_targets(tmp_path, key):
    p = board(tmp_path / "src")
    path = p.manifest.parent / "b.epcb2"
    lines = path.read_bytes().splitlines(keepends=True)
    for i, b in enumerate(lines):
        if b.startswith(('{"type":"' + key + '"').encode()):
            lines[i] = b.replace(b'"locked":false', b'"locked":true')
    path.write_bytes(b"".join(lines))
    p = Project.read(p.manifest)
    with pytest.raises(ValueError):
        PCB(p).place_silk(["U1"], expected_digest=p.digest, angle=0)


def rule(kind, name, state="DEFAULT", **context):
    return row(
        "RULE", (kind, name), ruleState=state, ruleContext={"unit": "mm", **context}
    )


@pytest.mark.parametrize(
    ("order", "winner"), [(4, "other"), (1, "region"), (3, None), (None, None)]
)
def test_conflict_and_precedence(tmp_path, order, winner):
    p = board(
        tmp_path / "src",
        row("REGION", "R", layerId=1, name="R"),
        rule("OTHER", "base"),
        rule("OTHER", "region", "NORMAL"),
        rule("OTHER", "other", "NORMAL"),
        row(
            "RULE_SELECTOR",
            (["REGION", "R"],),
            ruleOrder=order,
            ruleKeyValue={"OTHER": "region"},
        ),
        row(
            "RULE_SELECTOR",
            (["NET_TO_NET", "D-", "D+"],),
            ruleOrder=3,
            ruleKeyValue={"OTHER": "other"},
        ),
    )
    report = PCB(p).rules(net="D+", peer="D-", regions=["R"])
    if winner:
        assert report["effective"]["OTHER"]["rule"] == winner
        assert report["effective"]["OTHER"]["selectors"][0]["type"] == "RULE_SELECTOR"
    else:
        assert "OTHER" not in report["effective"] and report["status"] == "unresolved"
        assert report["unresolved"]
    assert PCB(p).rules(net="D+", peer="D-")["effective"]["OTHER"]["rule"] == "other"


def test_length_and_pair_checks(tmp_path):
    p = board(
        tmp_path / "src",
        row("NET_CLASS", ("bus",), nets=["D+", "D-"]),
        rule(
            "DIFFER_ENTAIL",
            "pair",
            differPairLenTolerMax=2,
            spacing={"content": [{"layerId": 1, "spacMin": 6, "spacDef": 7}]},
            stroWidth={
                "content": [{"layerId": 1, "stroMin": 4, "stroDef": 6, "stroMax": 20}]
            },
        ),
        rule("NET_LENGTH_TOLERANCE", "length", netLengthTolerance=10),
        row(
            "RULE_SELECTOR",
            (["NET_CLASS", "bus"],),
            ruleOrder=2,
            ruleKeyValue={"NET_LENGTH_TOLERANCE": ["length", "D+"]},
        ),
        row(
            "LINE",
            "a",
            startX=0,
            startY=0,
            endX=100,
            endY=0,
            width=6,
            layerId=1,
            netName="D+",
        ),
        row(
            "LINE",
            "b",
            startX=0,
            startY=10,
            endX=105,
            endY=10,
            width=6,
            layerId=1,
            netName="D-",
        ),
    )
    report = PCB(p).rules(net="D+", peer="D-")
    assert report["pairs"]["USB"]["length"]["difference_mm"] == pytest.approx(0.127)
    assert report["pairs"]["USB"]["length"]["status"] == "outside"
    assert report["equal_length"]["group"]["status"] == "within"
    (gap,) = report["comparison"]["parallel_straights_mm"]
    assert gap["gap"] == pytest.approx(0.1016) and gap["status"] == "below"
    assert report["effective"]["NET_LENGTH_TOLERANCE"]["target"] == "D+"


def test_tangent_and_same_net_dangling():
    from easyeda_powertoys.copper import CopperBoard, Trace
    from easyeda_powertoys.design import Pad
    from shapely import Point, Polygon, box

    land = Point(0, 0).buffer(0.25)
    cut = Point(1, 0.5).buffer(0.4)
    pads = [
        Pad("A", "1", "N", (1,), (0, 0), land, land, Polygon(), False),
        Pad("H", "", "", (1, 2), (1, 0.5), cut, cut, cut, False),
    ]
    b = CopperBoard(
        pads, [Trace("N", 1, 0.2, (0, 0), (2, 0))], [], [], box(-2, -2, 3, 3)
    )
    check = b.audit()
    assert not check["disconnected"] and check["open_ends"] == [("N", 0, (2, 0))]


def test_unknown_rule_priority_and_time_are_not_length_passes(tmp_path):
    p = board(
        tmp_path / "src",
        rule("NET_LENGTH_TOLERANCE", "len", unit="ps", netLengthTolerance=2),
        rule("OTHER", "base"),
        row(
            "RULE_SELECTOR",
            (["future", "unknown"],),
            ruleOrder=3,
            ruleKeyValue={"OTHER": "base"},
        ),
    )
    result = PCB(p).rules(net="D+")
    assert result["status"] == "unresolved" and result["effective"] == {}
    assert result["equal_length"]["group"]["status"] == "unresolved"
    assert result["pairs"]["USB"]["length"]["status"] == "unresolved"


def test_preserve_locked_regions_and_wrong_scope(tmp_path):
    from easyeda_powertoys.design import Design

    project = board(
        tmp_path / "src",
        row("REGION", "r", regionType="PROHIBIT", locked=True),
        row("POUR", "p", netName="D+", locked=False),
        row("LINE", "t", netName="D+", layerId=1, locked=False),
    )
    d = Design(project.streams["b.epcb2"].documents())
    for target in (["r"], ["r", "p"], ["p", "missing"]):
        with pytest.raises(ValueError):
            d.remove_areas(target, allowed_nets={"D+"}, allowed_keepouts={"r"})
    with pytest.raises(ValueError):
        d.remove_routes(["t"], allowed_nets={"D-"})
    assert {"r", "p", "t"} <= {h.get("id") for h, _ in d.doc}


def test_reject_unrelated_change_during_refill(tmp_path):
    from easyeda_powertoys.pcb import verify_refill

    source = board(tmp_path / "src")
    changed = board(tmp_path / "changed", row("FUTURE", "other", note="unexpected"))
    with pytest.raises(ValueError, match="scope"):
        verify_refill(source, changed, {}, {})


def test_reopen_requires_inner_raw_report(tmp_path):
    pytest.importorskip("shapely")
    from easyeda_powertoys.pcb import verify_reopen

    with pytest.raises(ValueError, match="report"):
        verify_reopen(
            board(tmp_path / "src"), {}, {"schema": "native-check/2", "report": {}}
        )


def test_native_check_reader_distinguishes_summary_and_receipt(tmp_path):
    import json

    from easyeda_powertoys.native import read_check, seal

    project = board(tmp_path / "src")
    pcb = project.board()
    check = tmp_path / "out.json"
    summary = {"status": "failed", "pcb_drc": 1}
    report = {
        "project_sha256": project.digest,
        "board": pcb.title,
        "pcb": pcb.pcb.uuid,
        "sheets": {s.uuid: {} for s in pcb.sheets},
    }
    full = seal(
        {
            "schema": "native-check/2",
            "summary": summary,
            "report": report,
            "files": project.files,
        }
    )
    check.write_text(json.dumps(full))
    assert read_check(check, project) == full
    for wrong in [
        summary,
        full | {"summary": {"status": "passed"}},
        seal(
            {k: v for k, v in full.items() if k != "sha256"}
            | {"report": report | {"pcb": "wrong"}}
        ),
    ]:
        check.write_text(json.dumps(wrong))
        with pytest.raises(ValueError):
            read_check(check, project)
