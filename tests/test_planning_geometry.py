"""Layer-aware search before placement and after fabrication."""

import pytest
from easyeda_powertoys import geometry, route_checks
from easyeda_powertoys.copper import CopperBoard
from easyeda_powertoys.design import MIL, Design
from shapely import Point, box


def layout():
    doc = [
        ({"type": "DOCHEAD"}, {"docType": "PCB", "uuid": "p"}),
        (
            {"type": "POLY", "id": "border"},
            {"layerId": 11, "path": ["R", 0, 0, 500, 500, 0, 0]},
        ),
    ]
    for name, layer, height in (("P", 1, 2), ("N", 1, 2.375), ("B", 2, 2)):
        doc.append(
            (
                {"type": "LINE", "id": name},
                {
                    "netName": name,
                    "layerId": layer,
                    "width": 0.2 / MIL,
                    "startX": 1 / MIL,
                    "endX": 6 / MIL,
                    "startY": -height / MIL,
                    "endY": -height / MIL,
                    "locked": False,
                },
            )
        )
    return Design({"p": doc})


def test_plan_query_is_a_snapshot_and_returns_exact_distance_in_source_order():
    d = layout()
    index = geometry.FeatureIndex.from_design(d)
    assert index.evidence == "plan"
    assert [f.name for f in index.query(Point(2, 2), 1, clearance=0.28)] == ["P", "N"]
    assert [f.name for f in index.query(Point(2, 2), 2)] == ["B"]
    assert not index.query(Point(6.09, 2.09), 1)
    d.remove_routes(["P"], allowed_nets={"P"})
    assert not geometry.FeatureIndex.from_design(d).query(Point(2, 2), 1)
    assert len(index.query(Point(2, 2), 1)) == 1
    for geom, layer, gap in [
        (Point(), 1, 0),
        (Point(1, 2), 8, 0),
        (Point(1, 2), 1, -0.1),
    ]:
        with pytest.raises(ValueError):
            index.query(geom, layer, clearance=gap)


def test_unfilled_spacing_is_explicit_and_keeps_conflict_witnesses():
    d = layout()
    r = route_checks.check_plan_spacing(d, 0.2)
    assert r["evidence"] == "plan" and "pours" in r["excluded"]
    assert r["minimum"]["mm"] == pytest.approx(0.175)
    (hit,) = r["conflicts"]
    assert hit["objects"] == ["P", "N"] and hit["layer"] == 1
    assert route_checks.check_plan_spacing(d, 0.17)["status"] == "checked"
    assert route_checks.check_plan_spacing(d, 0.2, net="B")["status"] == "unresolved"
    with pytest.raises(ValueError):
        list(geometry.features(CopperBoard.plan_geometry(d)))


def test_query_physical_fill_keeps_hole_and_rejects_invalid_layer():
    board = CopperBoard.from_design(layout(), [])
    board.zones.append(("G", 2, box(1, 4, 4, 7).difference(box(2, 5, 3, 6))))
    index = geometry.FeatureIndex.from_board(board)
    assert index.evidence == "supplied"
    assert not index.query(Point(2.5, 5.5), 2)
    assert index.query(Point(2.5, 5.5), 2, clearance=0.5)[0].kind == "pour"
    assert not index.query(Point(2, 4), 1)


def test_saved_comparison_separates_only_host_revision_fields():
    from easyeda_powertoys import candidate

    before = layout()
    before.doc[0][1].update(version="1", client="old", updateTime=7)
    after = before.fork()
    after.remove_routes(["N"], allowed_nets={"N"})
    after.doc[0][1].update(version="2", client="new", updateTime=9)
    with pytest.raises(ValueError):
        candidate.changes(before, after)
    report = candidate.compare_saved(before, after)
    assert report["changes"]["routing"] == [("LINE", "N")]
    assert report["revision"] == {
        "version": ("1", "2"),
        "client": ("old", "new"),
        "updateTime": (7, 9),
    }
    assert after.doc[0][1]["client"] == "new" and before.doc[0][1]["client"] == "old"
    with pytest.raises(ValueError):
        candidate.changes(before, after)
    after.doc[0][1]["custom"] = "unapproved"
    with pytest.raises(ValueError):
        candidate.compare_saved(before, after)


def test_saved_comparison_rejects_locked_route_change():
    from easyeda_powertoys import candidate

    before = layout()
    before.doc[-1][1]["locked"] = True
    after = before.fork()
    after.doc[-1][1]["width"] = 1
    with pytest.raises(ValueError):
        candidate.compare_saved(before, after)


def test_reference_obstacles_resolve_crossings_and_holes_but_not_isolated_voids():
    from easyeda_powertoys.copper import Via

    board = CopperBoard.from_design(layout(), [])
    board.zones.append(("G", 2, box(0, 0, 8, 6).difference(box(0, 1.5, 7, 2.5))))
    board.vias.append(Via("G", (4, 2), 0.55, 0.2, "hole"))
    detail = geometry.reference_details(board, board.traces[:1], "G")
    hits = geometry.reference_obstacles(board, detail)
    assert {(x["kind"], x["name"]) for x in hits[1]} == {
        ("track", "B"),
        ("hole", "hole"),
    }
    assert all(x["layer"] == 2 and x["area"] > 0 for x in hits[1])
    board.vias.clear()
    board.traces.pop()
    detail = geometry.reference_details(board, board.traces[:1], "G")
    assert detail[1]["status"] == "gap"
    assert geometry.reference_obstacles(board, detail) == {1: []}


def test_edge_conflicts_include_tracks_crossing_concave_outline_and_internal_cutout():
    boundary = (
        box(0, 0, 10, 10).difference(box(3, -1, 5, 2.8)).difference(box(6, 1, 8, 4))
    )
    line = geometry.Feature("track", "usb", "P", (1,), box(1, 2, 9, 2.1))
    near = geometry.Feature("via", "via1", "GND", (1, 2), Point(2.8, 1).buffer(0.1))
    at_edge = geometry.Feature("pad", "J1.1", "P", (1,), box(0, 3, 1, 4))
    assert geometry.edge_conflicts([near, at_edge], boundary) == []
    (hit,) = geometry.edge_conflicts([line], boundary)
    assert hit["name"] == "usb" and hit["outside_mm2"] == pytest.approx(0.4)
    assert not boundary.covers(Point(hit["xy"]))
    assert hit["distance_mm"] == 0
    close = geometry.edge_conflicts([near, at_edge], boundary, clearance=0.15)
    assert [c["name"] for c in close] == ["via1", "J1.1"]
    assert close[0]["distance_mm"] == pytest.approx(0.1)
    assert not close[0]["outside_mm2"]
    with pytest.raises(ValueError):
        geometry.edge_conflicts([], boundary, clearance=-1)


def test_npth_conflicts_identify_unnumbered_holes_on_both_sides():
    d = layout()
    for label, x in (("a", 2), ("b", 5)):
        d.doc.append(
            (
                {"type": "PAD", "id": label},
                {
                    "num": "",
                    "layerId": 12,
                    "plated": False,
                    "centerX": x / MIL,
                    "centerY": -1.23 / MIL,
                    "padAngle": 0,
                    "relativeAngle": 0,
                    "padOffsetX": 0,
                    "padOffsetY": 0,
                    "hole": {"holeType": "ROUND", "width": 1 / MIL, "height": 1 / MIL},
                    "defaultPad": {
                        "padType": "ELLIPSE",
                        "width": 1 / MIL,
                        "height": 1 / MIL,
                    },
                    "specialPad": [],
                },
            )
        )
    hits = geometry.npth_conflicts(d, 0.2)
    assert [(r["local_id"], r["name"], r["layer"]) for r in hits] == [
        ("a", "P", 1),
        ("a", "B", 2),
        ("b", "P", 1),
        ("b", "B", 2),
    ]
    assert all(r["distance"] == pytest.approx(0.17) for r in hits)
    assert not geometry.npth_conflicts(d, 0.16)
    with pytest.raises(ValueError):
        geometry.npth_conflicts(layout(), float("nan"))


def route_rules():
    def entry(form):
        return {"default": {"isSetDefault": True, "unit": "mm", "form": form}}

    track = {"minValue": 0.15, "defaultValue": 0.2, "maxValue": 2.54}
    via = {
        "via" + which + "diameter" + limit: value
        for which, dims in (
            ("Outer", (0.4060000000000001, 0.6, 6.3)),
            ("Inner", (0.3, 0.305, 9.99)),
        )
        for limit, value in zip(("Min", "Default", "Max"), dims, strict=True)
    }
    physics = {
        "Track": entry({"status": 1, "data": {"1": track}}),
        "Via Size": entry(via),
    }
    return {
        "configuration": {"config": {"Physics": physics}},
        "region": [],
        "net_by_net": {},
        "net": [{"name": n, "type": "net"} for n in ("P", "N", "B")],
    }


def test_pro_diameters_are_not_source_radii():
    from easyeda_powertoys.electrical import route_sizes

    d = layout()
    d.doc.append(
        (
            {"type": "VIA", "id": "bad"},
            {
                "netName": "P",
                "centerX": 100,
                "centerY": -100,
                "viaType": "NORMAL",
                "viaDiameter": 0.406 / MIL,
                "holeDiameter": 0.25 / MIL,
            },
        )
    )
    rules = route_rules()
    assert route_sizes(rules, "P")["drill_mm"]["min"] == 0.3
    (hit,) = route_checks.plan_size_conflicts(d, rules)
    assert (hit["id"], hit["net"], hit["dimension"], hit["mm"]) == (
        "bad",
        "P",
        "drill_mm",
        0.25,
    )
    d.doc[-1][1]["holeDiameter"] = 0.3 / MIL
    assert not route_checks.plan_size_conflicts(d, rules)
    d.doc[2][1]["width"] = 0.12 / MIL
    assert route_checks.plan_size_conflicts(d, rules)[0]["id"] == "P"
    rules["region"] = [{"name": "zone"}]
    with pytest.raises(ValueError):
        route_checks.plan_size_conflicts(d, rules)


def test_unresolved_sizes_cannot_approve_a_candidate():
    from easyeda_powertoys.electrical import route_sizes

    for key, value in (("unit", "inch"), ("isSetDefault", False), ("form", {})):
        rules = route_rules()
        rules["configuration"]["config"]["Physics"]["Via Size"]["default"][key] = value
        with pytest.raises(ValueError):
            route_sizes(rules, "P")
    rules = route_rules()
    with pytest.raises(ValueError):
        route_sizes(rules, "missing")
    for bad in (True, float("nan"), 0, 0.32):
        rules["configuration"]["config"]["Physics"]["Via Size"]["default"]["form"][
            "viaInnerdiameterMin"
        ] = bad
        with pytest.raises(ValueError):
            route_sizes(rules, "P")
