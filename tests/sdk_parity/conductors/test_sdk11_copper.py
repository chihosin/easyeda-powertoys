"""Physical-copper witnesses from exact dimensions and adversarial readbacks."""

from dataclasses import replace
from pathlib import Path
from runpy import run_path

import pytest
from easyeda_powertoys.copper import CopperBoard, Trace
from easyeda_powertoys.design import Design, Pad
from easyeda_powertoys.stackup import Stackup, through_span
from shapely import Point, Polygon, box


@pytest.fixture
def doc():
    return run_path(str(Path(__file__).parents[2] / "test_stackup.py"))["source"]()


def test_positive_contact_and_crossing_short():
    board = CopperBoard(
        [],
        [
            Trace("N", 1, 0.2, (0, 0), (10, 0), "main"),
            Trace("N", 1, 0.2, (2, 0), (2, 1), "branch"),
            Trace("V", 1, 0.2, (4, -1), (4, 1), "foreign"),
            Trace("Z", 2, 0.2, (5, -1), (5, 1), "opposite"),
        ],
        [],
        [],
        box(-2, -2, 12, 2),
    )
    legacy = board.audit()
    assert legacy["shorts"] == [("main", "foreign")]
    assert legacy["disconnected"] == {}
    findings = board.audit_findings()
    (short,) = [f for f in findings if f.code == "SHORT"]
    assert short.evidence == "supplied"
    assert short.objects == ("main", "foreign") and short.nets == ("N", "V")
    assert short.layers == (1, 1)
    assert len(short.points_mm) == 2
    assert all(abs(x - 4) <= 0.10001 and abs(y) <= 0.10001 for x, y in short.points_mm)
    ends = {f.points_mm[0] for f in findings if f.code == "OPEN_END"}
    assert ends == {p for _, _, p in legacy["open_ends"]}
    assert (2, 0) not in ends and (2, 1) in ends


def test_one_drill_splits_one_trace_into_two_locatable_parts(doc):
    stack = Stackup.read(doc)
    pad = Pad(
        "MH",
        "1",
        "",
        stack.layers,
        (5, 0),
        Polygon(),
        Polygon(),
        Point(5, 0).buffer(0.4),
        False,
    )
    board = CopperBoard(
        [pad],
        [Trace("N", 16, 0.2, (0, 0), (10, 0), "signal")],
        [],
        [],
        box(-1, -1, 11, 1),
        stack,
    )
    assert board.audit()["disconnected"] == {"N": [["signal"], ["signal"]]}
    (gap,) = [f for f in board.audit_findings() if f.code == "DISCONNECTED"]
    assert gap.objects == ("signal", "signal") and gap.layers == (16, 16)
    assert gap.nets == ("N", "N")
    left, right = sorted(gap.points_mm)
    assert 4.59 < left[0] < 4.62 and 5.38 < right[0] < 5.41
    assert all(abs(y) <= 0.101 for x, y in gap.points_mm)


def test_point_only_islands_and_missing_fill():
    board = CopperBoard(
        [],
        [],
        [],
        [("G", 1, box(0, 0, 2, 2)), ("G", 1, box(2, 2, 4, 4))],
        box(-1, -1, 5, 5),
        pour_ids=("a", "b"),
    )
    findings = board.audit_findings()
    assert {f.objects for f in findings if f.code == "ISOLATED_FILL"} == {
        ("a",),
        ("b",),
    }
    (point,) = [f for f in findings if f.code == "POINT_CONTACT"]
    assert point.points_mm == ((2.0, 2.0), (2.0, 2.0))
    board.zones.clear()
    with pytest.raises(ValueError, match="fill"):
        board.audit()
    with pytest.raises(ValueError, match="fill"):
        board.audit_findings()


def test_plan_and_readback_evidence(doc):
    design = Design({"pcb": doc})
    plan = CopperBoard.plan_geometry(design)
    assert plan.evidence == "plan"
    assert len(plan) == 4
    saved = CopperBoard.from_saved(design)
    assert saved.evidence == "saved"
    design.needs_repour = True
    assert CopperBoard.plan_geometry(design).evidence == "plan"
    with pytest.raises(ValueError, match="repour"):
        CopperBoard.from_saved(design)
    with pytest.raises(ValueError, match="receipt"):
        CopperBoard.from_report(
            design,
            {"schema": "native-check/2", "report": {"pcb": "pcb"}, "sha256": "stale"},
        )
    with pytest.raises(ValueError, match="stackup"):
        CopperBoard.from_report(design, {"pcb": "pcb"})


@pytest.mark.parametrize(
    "overrides",
    [
        {"viaType": "BURIED"},
        {"viaType": "BLIND"},
        {"startLayerId": True},
        {"startLayer": 15},
        {"endLayerId": 16},
        {"isBlind": True},
    ],
)
def test_unknown_or_conflicting_via_span_refused(doc, overrides):
    with pytest.raises(ValueError, match="via-X"):
        through_span(
            {"viaType": "NORMAL", **overrides}, Stackup.read(doc).layers, "via-X"
        )


def test_missing_and_invalid_dielectrics_are_never_zero_length(doc):
    stack = Stackup.read(doc)
    with pytest.raises(ValueError, match="dielectric"):
        replace(stack, dielectric_mm=(0.5,))
    with pytest.raises(ValueError, match="thickness"):
        replace(stack, dielectric_mm=(0.5, float("nan"), 0.5))
    del doc[4][1]["thickness"]
    with pytest.raises(ValueError, match="thickness"):
        Stackup.read(doc)


def test_edited_snapshot_must_not_claim_its_original_evidence(doc):
    saved = CopperBoard.from_saved(Design({"pcb": doc}))
    t = Trace("N", 1, 0.2, (2, 2), (3, 2), "added")
    copy = replace(saved, traces=[t])
    assert copy.evidence == "supplied"
    saved.traces.append(t)
    with pytest.raises(ValueError, match="Stale"):
        saved.audit()


def test_raw_native_fill_must_match_its_pcb_source(doc):
    import json

    from easyeda_powertoys.native import encode_documents

    stack = [
        dict(
            doc[i + 1][1],
            layerId=json.loads(doc[i][0]["id"])[1],
            layerType=doc[i][1]["layerType"],
        )
        for i in range(1, 15, 2)
    ]
    path = [[2, -2, "L", 5, -2, 5, -6, 2, -6, 2, -2]]
    zone = {
        "netName": "G",
        "layerId": 1,
        "pourType": {"pourType": "SOLID", "fineness": 2},
        "path": path,
    }
    doc.extend(
        [
            ({"type": "POUR", "id": "plane"}, zone),
            (
                {"type": "POURED", "id": '["POURED","plane"]'},
                {"pourFill": [{"strokeWidth": 0, "fill": True, "path": path}]},
            ),
        ]
    )
    design = Design({"pcb": doc})
    copper = [
        {
            "Layer": 1,
            "PourPrimitiveId": "plane",
            "fills": [{"fill": True, "width": 0, "path": path}],
        }
    ]
    report = {
        "pcb": "pcb",
        "source": encode_documents(design.docs),
        "stackup": {"unit": "mil", "layers": stack},
        "components": [],
        "copper": copper,
    }
    board = CopperBoard.from_report(design, report)
    assert board.evidence == "native"
    copper[0]["fills"][0]["path"] = [[2, -2, "L", 4, -2, 4, -6, 2, -6, 2, -2]]
    with pytest.raises(ValueError, match="fill.*plane"):
        CopperBoard.from_report(design, report)
    copper[0]["fills"][0]["path"] = path
    design.doc[-2][1]["netName"] = "other"
    with pytest.raises(ValueError, match="pour.*plane"):
        CopperBoard.from_report(design, report)


def test_evidence_error_classifies_missing_vs_stale(doc):
    from easyeda_powertoys.copper import CopperEvidenceError

    doc.append(
        (
            {"type": "POUR", "id": "plane"},
            {
                "netName": "G",
                "layerId": 1,
                "pourType": {"pourType": "SOLID", "fineness": 2},
            },
        )
    )
    design = Design({"pcb": doc})
    with pytest.raises(CopperEvidenceError, match="plane") as missing:
        CopperBoard.from_saved(design)
    assert missing.value.code == "MISSING_COPPER"
    design.needs_repour = True
    with pytest.raises(CopperEvidenceError) as stale:
        CopperBoard.from_design(design, [])
    assert stale.value.code == "STALE_COPPER"


def test_reject_relocated_or_resized_standalone_hole(doc):
    import json

    from easyeda_powertoys.copper import CopperEvidenceError
    from easyeda_powertoys.native import encode_documents

    stack = [
        dict(
            doc[i + 1][1],
            layerId=json.loads(doc[i][0]["id"])[1],
            layerType=doc[i][1]["layerType"],
        )
        for i in range(1, 15, 2)
    ]
    pad = {
        "netName": "",
        "num": "MH1",
        "layerId": 12,
        "centerX": 200,
        "centerY": -100,
        "hole": {"holeType": "ROUND", "width": 80, "height": 80},
        "plated": False,
        "defaultPad": {"padType": "ELLIPSE", "width": 80, "height": 80},
        "specialPad": [],
        "padOffsetX": 0,
        "padOffsetY": 0,
        "relativeAngle": 0,
        "padAngle": 0,
    }
    doc.append(({"type": "PAD", "id": "mount"}, pad))
    design = Design({"pcb": doc})
    report = {
        "pcb": "pcb",
        "stackup": {"unit": "mil", "layers": stack},
        "components": [],
        "copper": [],
    }
    report["source"] = encode_documents({"pcb": doc})
    assert CopperBoard.from_report(design, report).evidence == "native"
    for change in [
        {"centerX": 201},
        {"hole": dict(pad["hole"], width=60)},
        {"plated": True},
    ]:
        data = doc[:-1] + [(doc[-1][0], pad | change)]
        report["source"] = encode_documents({"pcb": data})
        with pytest.raises(CopperEvidenceError, match="mount"):
            CopperBoard.from_report(design, report)
