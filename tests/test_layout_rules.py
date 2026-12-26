"""Pre-placement rule review and selective import on a synthetic Pro board."""

from copy import deepcopy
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


def _settings(p, unit="mm"):
    scale = MIL if unit == "mm" else 1

    def default(**form):
        return {"isSetDefault": True, "unit": unit, "form": form}

    def layers(**fields):
        return {"status": 1, "data": {"1": fields}}

    def pad(mode, gap, spoke):
        return layers(
            connectMode=int(mode == "DIRECT"),
            lineClearance=gap * scale,
            lineWidth=spoke * scale,
        )

    matrix = [[p.track_clearance_mil * scale] + [7 * scale] * i for i in range(4)]
    matrix.extend([[p.pour_clearance_mil * scale] * 5, [13 * scale] * 5])
    safe = dict(
        default(),
        status=0,
        row=[*LABELS, "Hole"],
        column=LABELS,
        tables={"1": {"status": 1, "content": matrix}},
    )
    track = default(
        **layers(
            minValue=p.track_min_mil * scale,
            defaultValue=p.track_mil * scale,
            maxValue=100 * scale,
        )
    )
    via = default(
        viaOuterdiameterMin=p.via_min_outer_mil * scale,
        viaInnerdiameterMin=p.via_min_drill_mil * scale,
        viaOuterdiameterDefault=p.via_outer_mil * scale,
        viaInnerdiameterDefault=p.via_drill_mil * scale,
        viaOuterdiameterMax=80 * scale,
        viaInnerdiameterMax=40 * scale,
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


def test_mil_preview_keeps_original_values_and_source(seed):
    project, reports = seed
    profile = replace(BASE, track_min_mil=5, track_mil=10)
    report = _report(profile)
    report["ruleSet"] = _settings(profile, "mil")
    original = deepcopy(report)
    reports.append(report)
    preview = review_layout_rules(None, project)
    assert preview["current"] == preview["proposed"] == asdict(profile)
    assert preview["changes"] == {}
    assert preview["limits_mil"] == {"track": 100, "outer": 80, "drill": 40}
    assert preview["retained_clearances_mil"]["Hole"]["Track"] == 13
    assert report == original
    assert Project.read(project.manifest).files == project.files


def test_each_selected_rule_uses_its_own_unit(seed):
    from easyeda_powertoys.electrical import (
        route_sizes,
        spacing_table,
        thermal_defaults,
    )

    project, reports = seed
    report = _report()
    rules = report["ruleSet"]
    config = rules["configuration"]["config"]
    mil = _settings(BASE, "mil")["configuration"]["config"]
    config["Physics"]["Via Size"] = mil["Physics"]["Via Size"]
    config["Spacing"] = mil["Spacing"]
    config["Plane"] = mil["Plane"]
    rules["net"][0]["Track"] = "default"
    sizes = route_sizes(rules, "PWR")
    assert sizes["width_mm"]["default"] == pytest.approx(0.2032)
    assert sizes["diameter_mm"]["default"] == pytest.approx(0.508)
    assert sizes["drill_mm"]["default"] == pytest.approx(0.3048)
    assert spacing_table(rules, "PWR")["mm"]["Via"]["Track"] == pytest.approx(0.1524)
    (zone,) = thermal_defaults(rules, "PWR", multi=False)
    assert zone["gap"] == pytest.approx(0.1778)
    assert zone["width"] == pytest.approx(0.1524)
    reports.append(report)
    assert review_layout_rules(None, project)["current"] == asdict(BASE)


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


def layered_report(unit="mil", *, inner=False):
    """Two outer layers and two declared signal layers, optionally enabled."""
    r = _report()
    rules = r["ruleSet"] = _settings(BASE, unit)
    pads = rules["configuration"]["config"]["Plane"]["Copper Zone"]["zone"]["form"]
    for name in ("single", "multi"):
        data = pads[name + "LayerPadModel"]["data"]
        data["1"]["lineAngle"] = 90
        for key in ["2"] if name == "single" else ["2", "15", "16"]:
            data[key] = data["1"].copy()
    pads["trackConnectModel"] = {
        "status": 1,
        "data": {key: {"trackConnectMode": 0} for key in ("1", "2", "15", "16")},
    }
    doc = _source()
    r["stackup"] = {"unit": "mil", "layers": []}
    for n, kind in [
        (1, "TOP"),
        (361, "SUBSTRATE"),
        (15, "SIGNAL"),
        (362, "SUBSTRATE"),
        (16, "SIGNAL"),
        (363, "SUBSTRATE"),
        (2, "BOTTOM"),
    ]:
        enabled = inner or n in (1, 2, 361)
        doc.append(
            (
                {"type": "LAYER", "id": compact(["LAYER", n])},
                {"layerType": kind, "use": enabled},
            )
        )
        if enabled:
            r["stackup"]["layers"].append(
                {
                    "layerId": n,
                    "layerType": kind,
                    "thickness": 1,
                    "zIndex": len(r["stackup"]["layers"]),
                }
            )
    r["source"] = encode_documents({"p": doc})
    return r, pads


@pytest.mark.parametrize("unit", ["mil", "mm", "mixed"])
@pytest.mark.parametrize("inner", [False, True])
def test_preview_equivalent_copper_rows_preserves_layers_and_units(seed, unit, inner):
    project, reports = seed
    r, pads = layered_report("mm" if unit == "mm" else "mil", inner=inner)
    if unit == "mixed":
        r["ruleSet"]["configuration"]["config"]["Physics"] = _settings(BASE)[
            "configuration"
        ]["config"]["Physics"]
    original = deepcopy(r)
    reports.append(r)
    review = review_layout_rules(None, project)
    assert review["current"] == asdict(BASE) and not review["changes"]
    assert review["copper_rule_layers"] == {
        name: sorted(map(int, group["data"])) for name, group in pads.items()
    }
    assert original == r and Project.read(project.manifest).files == project.files
    reports.append(r)
    with pytest.raises(ValueError, match="Layer-specific"):
        review_layout_rules(None, project, TARGET)


@pytest.mark.parametrize(
    "case,match",
    [
        ("gap", "multiLayerPadModel.*2.*lineClearance"),
        ("angle", "singleLayerPadModel.*2.*lineAngle"),
        ("extra", "multiLayerPadModel.*16.*extra"),
        ("track", "trackConnectModel.*15.*trackConnectMode"),
        ("missing", "multiLayerPadModel.*16"),
        ("bottom", "singleLayerPadModel.*2"),
        ("unknown", "multiLayerPadModel.*99"),
        ("inactive", "singleLayerPadModel.*status"),
        ("track_scope", "trackConnectModel.*status"),
        ("ambiguous", "multiLayerPadModel.*layerId"),
        ("mixed_type", "multiLayerPadModel.*2.*connectMode"),
        ("invalid_base", "multiLayerPadModel.*1.*missing"),
        ("missing_field", "multiLayerPadModel.*1.*lineClearance"),
        ("missing_track_mode", "trackConnectModel.*1.*trackConnectMode"),
    ],
)
def test_ambiguous_copper_defaults_name_the_group_and_affected_layers(
    seed, case, match
):
    project, reports = seed
    report, groups = layered_report(inner=True)
    smd = groups["singleLayerPadModel"]
    pth = groups["multiLayerPadModel"]["data"]
    track = groups["trackConnectModel"]
    if case == "gap":
        pth["2"]["lineClearance"] += 1
    if case == "angle":
        smd["data"]["2"]["lineAngle"] = 45
    if case == "extra":
        pth["16"]["extra"] = 0
    if case == "track":
        track["data"]["15"]["trackConnectMode"] = 1
    if case == "missing":
        del pth["16"]
    if case == "bottom":
        smd["data"]["15"] = smd["data"].pop("2")
    if case == "unknown":
        pth["99"] = pth["1"].copy()
    if case == "inactive":
        smd["status"] = False
    if case == "track_scope":
        track["status"] = 0
    if case == "ambiguous":
        pth["2"]["layerId"] = 1
    if case == "mixed_type":
        pth["2"]["connectMode"] = True
    if case == "invalid_base":
        del pth["1"]
        pth["1"] = None
    if case == "missing_field":
        for row in pth.values():
            del row["lineClearance"]
    if case == "missing_track_mode":
        track["data"] = {"1": {"other": 0}}
    reports.append(report)
    with pytest.raises(ValueError, match=match):
        review_layout_rules(None, project)


def test_single_copper_row_must_match_its_layer_key(seed):
    project, reports = seed
    report = _report()
    pads = report["ruleSet"]["configuration"]["config"]["Plane"]["Copper Zone"]["zone"][
        "form"
    ]
    pads["singleLayerPadModel"]["data"]["1"]["layerId"] = 2
    reports.append(report)
    with pytest.raises(ValueError, match="singleLayerPadModel.*1.*layerId"):
        review_layout_rules(None, project)
