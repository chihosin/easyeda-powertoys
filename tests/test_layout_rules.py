"""Pre-placement rule review and selective import on a synthetic Pro board."""

from dataclasses import asdict, replace

import pytest
from easyeda_powertoys import Project, layout_rules
from easyeda_powertoys.design import MIL, records
from easyeda_powertoys.eprj3 import compact, decode
from easyeda_powertoys.layout_rules import LayoutRules, review_layout_rules
from easyeda_powertoys.native import encode_documents, read_documents

BASE = LayoutRules(
    track_min_mil=4,
    track_mil=8,
    track_clearance_mil=6,
    via_min_outer_mil=16,
    via_min_drill_mil=10,
    via_outer_mil=20,
    via_drill_mil=12,
    pour_clearance_mil=9,
    smd_connection="DIVERGENCE",
    smd_gap_mil=7,
    smd_spoke_mil=6,
    pth_connection="DIRECT",
    pth_gap_mil=8,
    pth_spoke_mil=8,
)
TARGET = replace(
    BASE,
    track_mil=5,
    via_outer_mil=16,
    via_min_drill_mil=12,
    smd_connection="DIRECT",
    pth_connection="DIVERGENCE",
    pth_gap_mil=10,
    track_clearance_mil=5,
    pour_clearance_mil=11,
)
LABELS = ["Track", "TH Pad", "Via", "SMD Pad", "Copper/Plane Zone"]


def _settings(p):
    def default(**form):
        return {"isSetDefault": True, "unit": "mm", "form": form}

    def layers(**fields):
        return {"status": 1, "data": {"1": fields}}

    def pad(mode, gap, spoke):
        return layers(
            connectMode=int(mode == "DIRECT"),
            lineClearance=gap * MIL,
            lineWidth=spoke * MIL,
        )

    matrix = [[p.track_clearance_mil * MIL] + [7 * MIL] * i for i in range(4)]
    matrix.extend([[p.pour_clearance_mil * MIL] * 5, [13 * MIL] * 5])
    safe = dict(
        default(),
        status=0,
        row=[*LABELS, "Hole"],
        column=LABELS,
        tables={"1": {"status": 1, "content": matrix}},
    )
    track = default(
        **layers(
            minValue=p.track_min_mil * MIL, defaultValue=p.track_mil * MIL, maxValue=2
        )
    )
    via = default(
        viaOuterdiameterMin=p.via_min_outer_mil * MIL,
        viaInnerdiameterMin=p.via_min_drill_mil * MIL,
        viaOuterdiameterDefault=p.via_outer_mil * MIL,
        viaInnerdiameterDefault=p.via_drill_mil * MIL,
        viaOuterdiameterMax=2,
        viaInnerdiameterMax=1,
    )
    pads = default(
        singleLayerPadModel=pad(p.smd_connection, p.smd_gap_mil, p.smd_spoke_mil),
        multiLayerPadModel=pad(p.pth_connection, p.pth_gap_mil, p.pth_spoke_mil),
    )
    config = {
        "Spacing": {"Safe Spacing": {"safe": safe}},
        "Plane": {"Copper Zone": {"zone": pads}},
        "Physics": {
            "Track": {"t": track, "wide": {"isSetDefault": False}},
            "Via Size": {"v": via},
        },
    }
    return {
        "configuration": {"config": config},
        "net": [{"type": "net", "name": "PWR", "Track": "wide"}],
        "region": [],
        "net_by_net": {},
    }


def _source():
    def rule(kind, name, **fields):
        return (
            {"type": "RULE", "id": compact(["RULE", kind, name])},
            {"ruleState": "DEFAULT", "ruleContext": fields},
        )

    def group(**values):
        return {"isOpen": True, "content": [{"layerId": 1, **values}]}

    return [
        ({"type": "DOCHEAD"}, {"docType": "PCB", "uuid": "p"}),
        rule("TRACK", "t", track=group(stroMin=4, stroDef=8, stroMax=70)),
        rule("RADIUS", "v", minRadius=8, minInner=5, defRadius=10, defInner=6),
        rule(
            "SAFE",
            "safe",
            isForAll="ALL",
            safeSpacing=[
                {
                    "layerId": 1,
                    "isOpen": True,
                    "content": [
                        [6],
                        [6, 7],
                        [6, 7, 7],
                        [6, 7, 7, 7],
                        [9] * 5,
                        [13] * 5,
                    ],
                }
            ],
        ),
        rule("COPPER", "zone", sglPad=group(spoAng=90), mulPad=group(spoAng=45)),
    ]


@pytest.fixture
def seed(tmp_path, monkeypatch):
    root = tmp_path / "board"
    (root / "pcb").mkdir(parents=True)
    path = root / "board.eprj3"
    path.write_text(
        compact(
            {
                "name": "board",
                "profile": {
                    "boards": {"b": {"uuid": "b", "title": "B"}},
                    "pcbs": {"p": {"uuid": "p", "board": "b"}},
                },
            }
        )
    )
    rows = _source()
    rows[1][1]["extension"] = "retain"
    (root / "pcb" / "p.epcb2").write_text(encode_documents({"p": rows[:2]}))
    project = Project.read(path)
    reports = []

    def examine(client, manifest, *, schematic, expected_digest):
        assert manifest != path and not schematic
        assert Project.read(manifest).digest == expected_digest
        return reports.pop(0)

    monkeypatch.setattr(layout_rules, "examine", examine)
    monkeypatch.setattr("easyeda_powertoys.native.validate_source", lambda *args: None)
    return project, reports


def _report(p=BASE, session="preview"):
    return {
        "pcb": "p",
        "session": session,
        "version": "4.1",
        "stackup": {"layers": [1, 2]},
        "ruleSet": _settings(p),
        "source": encode_documents({"p": _source()}),
    }


def test_export_and_confirmed_import(seed, tmp_path):
    project, reports = seed
    reports.extend([_report(), _report(), _report(), _report(TARGET, "independent")])
    exported = review_layout_rules(None, project)
    assert exported["current"] == asdict(BASE)
    assert exported["net_overrides"] == {"PWR": {"Track": "wide"}}
    preview = review_layout_rules(None, project, TARGET)
    assert preview["changes"]["track_mil"] == [8, 5]
    assert preview["via_ring_mil"] == 2
    dest = tmp_path / "copy"
    assert not dest.exists()
    result = review_layout_rules(
        None, project, TARGET, approved=preview["review_id"], destination=dest
    )
    assert result["verified_sha256"] == Project.read(result["manifest"]).digest
    assert Project.read(project.manifest).files == project.files
    doc = read_documents(dest / "pcb" / "p.epcb2")["p"]
    rules = {decode(h["id"])[1]: b for h, b in records(doc, "RULE")}
    assert rules["TRACK"]["extension"] == "retain"
    assert rules["TRACK"]["ruleContext"]["track"]["content"][0]["stroDef"] == 5
    assert rules["RADIUS"]["ruleContext"] == {
        "minRadius": 8,
        "minInner": 6,
        "defRadius": 8,
        "defInner": 6,
    }
    assert rules["SAFE"]["ruleContext"]["safeSpacing"][0]["content"] == [
        [5],
        [5, 7],
        [5, 7, 7],
        [5, 7, 7, 7],
        [11] * 5,
        [13] * 5,
    ]
    pads = rules["COPPER"]["ruleContext"]
    assert pads["sglPad"]["content"][0]["connType"] == "DIRECT"
    assert pads["mulPad"]["content"][0] == {
        "layerId": 1,
        "connType": "DIVERGENCE",
        "spoSpac": 10,
        "spoWidth": 8,
        "spoAng": 45,
    }


@pytest.mark.parametrize(
    "case",
    ["unapproved", "changed profile", "changed stack", "readback", "same session"],
)
def test_no_publication(seed, tmp_path, case):
    project, reports = seed
    reports.extend([_report(), _report(), _report(TARGET, "independent")])
    preview = review_layout_rules(None, project, TARGET)
    dest = tmp_path / "copy"
    approval = preview["review_id"]
    profile = TARGET
    if case == "unapproved":
        approval = None
    if case == "changed profile":
        profile = BASE
    if case == "changed stack":
        reports[0]["stackup"]["layers"].append(15)
    if case == "readback":
        reports[-1] = _report(BASE, "independent")
    if case == "same session":
        reports[-1]["session"] = "preview"
    with pytest.raises(ValueError, match="approved|Stale approval|readback mismatch"):
        review_layout_rules(None, project, profile, approved=approval, destination=dest)
    assert not dest.exists()
    assert Project.read(project.manifest).files == project.files


@pytest.mark.parametrize(
    "changes",
    [
        {"track_mil": True},
        {"via_drill_mil": 16},
        {"track_mil": 3},
        {"via_min_drill_mil": 17},
        {"pth_gap_mil": float("nan")},
        {"smd_connection": "automatic"},
    ],
)
def test_invalid_field(changes):
    with pytest.raises(ValueError):
        replace(TARGET, **changes)


def test_unsupported_selectors_and_unequal_spacing(seed):
    project, reports = seed
    for change in (
        {"region": [{}]},
        {"net_by_net": {"Safe Spacing": [{}]}},
        {"net": [{"type": "netClass"}]},
    ):
        r = _report()
        r["ruleSet"].update(change)
        reports.append(r)
        with pytest.raises(ValueError):
            review_layout_rules(None, project, TARGET)
    r = _report()
    safe = r["ruleSet"]["configuration"]["config"]["Spacing"]["Safe Spacing"]["safe"]
    safe["tables"]["1"]["content"][2][0] = 0.5
    reports.append(r)
    with pytest.raises(ValueError, match="Mixed clearances"):
        review_layout_rules(None, project, TARGET)


def test_escape_budget():
    assert TARGET.signal_channel_mm(2) == pytest.approx((2 * 5 + 3 * 5) * MIL)
    assert BASE.signal_channel_mm(2) > TARGET.signal_channel_mm(2)
    with pytest.raises(ValueError):
        TARGET.signal_channel_mm(0)


def test_profile_changes_placement_before_routing():
    from easyeda_powertoys import planning
    from shapely import LineString
    from test_design_planning import board

    centerline = LineString([(6.26, 8), (6.26, 10)])

    def place(rules):
        return planning.optimize_placement(
            board(),
            {"E": [(5, 9, 0), (7, 9, 0)]},
            movable={"E"},
            links=[("E.1", "F.1", 1)],
            reserved={1: centerline.buffer(rules.signal_channel_mm() / 2)},
            spacing=0.1,
            edge=0.25,
            courtyard_layer=76,
        )

    wide = place(replace(BASE, track_mil=10))
    narrow = place(TARGET)
    assert (wide.feasible, wide.poses["E"]) == (1, (5, 9, 0))
    assert (narrow.feasible, narrow.poses["E"]) == (2, (7, 9, 0))


def test_export_allowed_but_reject_routed_target_before_confirmation(seed):
    project, reports = seed
    reports.extend([_report(), _report()])
    pcb = project.manifest.parent / "pcb" / "p.epcb2"
    with pcb.open("a") as file:
        file.write('{"type":"VIA","id":"v"}||{"netName":"PWR"}|\n')
    routed = Project.read(project.manifest)
    assert review_layout_rules(None, routed)["current"] == asdict(BASE)
    with pytest.raises(ValueError, match="unrouted target"):
        review_layout_rules(None, routed, TARGET)
