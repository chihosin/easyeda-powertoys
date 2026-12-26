"""Numerical controls for final artwork, independent of electrical spacing."""

import pytest

pytest.importorskip("gerbonara")
pytest.importorskip("shapely")
from easyeda_powertoys.artwork import Drill
from easyeda_powertoys.copper import CopperBoard, Trace
from easyeda_powertoys.dfm import inspect_layers
from shapely import LineString, Polygon, box, union_all


def inspect(
    image,
    rules,
    *,
    tracks=(),
    vias=(),
    drills=(),
    mask=None,
    silk=None,
    sections=None,
    pads=(),
    exceptions=(),
):
    board = CopperBoard(list(pads), list(tracks), list(vias), [], box(0, 0, 10, 10))
    profile = {
        "id": "test",
        "exceptions": exceptions,
        "vendor": "fixture",
        "service": "rigid",
        "source": "https://example.org/spec",
        "revision": "1",
        "units": "mm",
        "finish": "test",
        "mask": "green",
        "routing": "mill",
        "layers": {1: {"role": "outer", "oz": 1}, 2: {"role": "outer", "oz": 1}},
        "rules": [dict(layer=1, **rule) for rule in rules],
    }
    return inspect_layers(
        board,
        {1: {"copper": image, "mask": mask, "silk": silk}},
        drills,
        profile,
        sections=sections,
    )


def test_positive_void_inside_one_polygon():
    a, b, c, d = (1, 1), (5, 1), (5, 1.25), (1, 1.25)
    tracks = [Trace("S", 1, 0.2, a, b, "a"), Trace("S", 1, 0.2, c, d, "b")]
    metal = LineString([a, b, c, d]).buffer(0.1)
    rules = [{"check": "gap", "minimum": 0.25, "relation": "same"}]
    report = inspect(metal, rules, tracks=tracks)
    (row,) = report["failed"]
    assert row["actual"] == pytest.approx(0.05)
    assert row["points"][0][0] == pytest.approx(3, abs=0.1)
    assert sorted(y for _, y in row["points"]) == pytest.approx([1.10, 1.15])
    assert (
        inspect(metal.union(box(0.9, 0.99, 5, 1.26)), rules, tracks=tracks)["failed"]
        == []
    )
    assert inspect(metal, rules)["unresolved"]
    with pytest.raises(ValueError):
        inspect(metal, [{"check": "gap", "minimum": float("nan")}])


def test_neck_and_residue():
    image = union_all(
        [
            box(1, 1, 3, 3),
            box(4, 1, 6, 3),
            box(2, 1.95, 5, 2.05),
            box(7, 7, 7.1, 7.1),
            Polygon([(1, 6), (2, 6), (1, 6.2)]),
        ]
    )
    result = inspect(
        image,
        [
            {"check": "width", "minimum": 0.15},
            {"check": "area", "minimum": 0.02},
            {"check": "angle", "minimum": 20},
        ],
    )
    assert {r["check"] for r in result["failed"]} == {"width", "area", "angle"}
    assert any(
        r["check"] == "width" and (3.5, 1.95) in r["points"] for r in result["failed"]
    )


@pytest.mark.parametrize("delta", [(0.3, 0), (0.18, 0.24), (0.6, 0), (0.36, 0.48)])
def test_swept_slot(delta):
    a = Drill("slot", True, 0.6, ((1, 1), (1 + delta[0], 1 + delta[1])))
    b = Drill("hit", False, 0.3, ((1, 1),))
    report = inspect(
        box(1, 1, 3, 3),
        [
            {"check": "slot_ratio", "minimum": 2, "plated": True},
            {"check": "hole_gap", "minimum": 0.1},
        ],
        drills=[a, b],
    )
    (row,) = [r for r in report["evaluated"] if r["check"] == "slot_ratio"]
    assert row["actual"] == pytest.approx(1.5 if delta[0] < 0.35 else 2)
    assert len(report["failed"]) == (2 if delta[0] < 0.35 else 1)


def test_masks_unclipped_edges_and_separate_processes():
    rules = [
        {"check": "edge", "process": "mill", "minimum": 0.2},
        {"check": "edge", "process": "score", "minimum": 0.4},
        {"check": "legend_mask", "minimum": 0.2},
        {"check": "mask_dam", "minimum": 0.2},
    ]
    image = box(0.3, 1, 2, 2)
    options = {
        "mask": union_all([box(0.5, 1, 0.9, 2), box(1, 1, 2, 2)]),
        "silk": box(0.5, 2.1, 2, 3),
    }
    r = inspect(
        image, rules, sections={"score": [LineString([(0, 0), (0, 10)])]}, **options
    )
    assert sorted(x["check"] for x in r["failed"]) == [
        "edge",
        "legend_mask",
        "legend_mask",
        "mask_dam",
    ]
    assert next(x for x in r["failed"] if x["check"] == "edge")[
        "actual"
    ] == pytest.approx(0.3)
    assert inspect(image, rules, **options)["unresolved"]
    assert inspect(box(-1, 1, -0.5, 2), rules[:1])["failed"]


def test_plane_does_not_enlarge_a_ring_and_unknown_finish_is_separate():
    from easyeda_powertoys.design import Pad

    hole = Drill("J/1", True, 0.6, ((1, 1),))
    pad = Pad(
        "J",
        "1",
        "G",
        (1, 2),
        (1, 1),
        box(0.6, 0.6, 1.4, 1.4),
        Polygon(),
        hole.sweep,
        True,
    )
    r = inspect(
        box(0, 0, 5, 5),
        [{"check": "ring", "minimum": 0.12}, {"check": "finished", "minimum": 0.4}],
        pads=[pad],
        drills=[hole],
    )
    assert r["failed"][0]["actual"] == pytest.approx(0.1)
    assert r["unresolved"][0]["check"] == "finished"


def test_shared_window_preserves_local_ids():
    from easyeda_powertoys.design import Pad

    pads = [
        Pad(
            "J",
            "1",
            "S",
            (1,),
            (x, 1),
            box(x - 0.2, 0.8, x + 0.2, 1.2),
            Polygon(),
            Polygon(),
            False,
            local_id=f"p{x}",
        )
        for x in (1, 2)
    ]
    r = inspect(
        box(0, 0, 3, 2),
        [{"check": "mask_dam", "minimum": 0.2}],
        mask=box(0.7, 0.7, 2.3, 1.3),
        pads=pads,
    )
    assert r["failed"][0]["objects"] == ["J.1#p1", "J.1#p2"]


def test_scope_validation_and_reversed_feature_pair():
    edge = box(0.2, 0.2, 3, 3)
    for rule in (
        {"check": "area", "plated": True},
        {"check": "width", "process": "mill"},
        {"check": "tool", "compensation_mm": 1},
        {"check": "mask_dam", "unused": ["A"]},
    ):
        assert inspect(edge, [dict(rule, minimum=0.2)], mask=edge)["unresolved"]
    pair = {"check": "gap", "minimum": 0.1, "pair": ["via", "track"]}
    with pytest.raises(ValueError, match="Conflicting"):
        inspect(edge, [pair, dict(pair, pair=["track", "via"], minimum=0.2)])


def test_split_edge_single_witness_and_thermal_exception():
    image = union_all([box(1, 1, 3, 1.2), box(3, 1, 5, 1.2), box(1, 1.25, 5, 1.45)])
    r = inspect(image, [{"check": "gap", "minimum": 0.1}])
    assert len(r["failed"]) == 1
    assert r["failed"][0]["extent_mm"] == pytest.approx(4)
    with pytest.raises(ValueError, match="exception"):
        inspect(
            image,
            [{"check": "gap", "minimum": 0.1}],
            exceptions=[{"check": "gap", "layer": 1, "objects": [], "reason": " "}],
        )


def test_mixed_hole_scope_crossings_and_coincident_tools():
    slots = [
        Drill("x", True, 0.4, ((1, 2), (3, 2))),
        Drill("y", False, 0.4, ((2, 1), (2, 3))),
        Drill("copy", True, 0.4, ((3, 2), (1, 2))),
    ]
    raw = inspect(
        box(1, 1, 4, 4), [{"check": "hole_gap", "minimum": 0.2}], drills=slots
    )
    assert len(raw["failed"]) == 3
    assert all(r["actual"] == 0 for r in raw["failed"])
    r = inspect(
        box(1, 1, 4, 4),
        [{"check": "hole_gap", "minimum": 0.2, "plated": True}],
        drills=slots,
    )
    assert len(r["failed"]) == 1
    assert r["failed"][0]["objects"] == ["copy", "x"]
    assert inspect(
        box(1, 1, 4, 4),
        [{"check": "hole_gap", "minimum": 0.2, "plated": False}],
        drills=slots,
    )["unresolved"]


def test_offset_hole_ring_inner_and_foreign_copper():
    from easyeda_powertoys.copper import Via
    from easyeda_powertoys.design import Pad
    from easyeda_powertoys.stackup import Stackup

    slot = Drill("P", True, 0.4, ((2, 2), (2.2, 2)))
    via = Drill("v", True, 0.2, ((3, 2),))
    pad = Pad(
        "P",
        "1",
        "G",
        (1, 15, 16, 2),
        (2, 2),
        box(1.5, 1.5, 2.45, 2.5),
        Polygon(),
        slot.sweep,
        True,
    )
    b = CopperBoard(
        [pad],
        [],
        [Via("G", (3, 2), 0.6, 0.2, "v", (15,))],
        [],
        box(0, 0, 5, 5),
        Stackup(
            (1, 15, 16, 2),
            ("TOP", "SIGNAL", "SIGNAL", "BOTTOM"),
            (0.035,) * 4,
            (0.5,) * 3,
            "fixture",
        ),
    )
    profile = {
        "id": "test",
        "vendor": "X",
        "source": "https://example.org/spec",
        "revision": "1",
        "service": "pcb",
        "units": "mm",
        "mask": "standard",
        "routing": "mill",
        "finish": "test",
        "layers": {
            k: {"role": "outer" if k < 3 else "inner", "oz": 1} for k in b.layers
        },
        "rules": [
            {"check": "ring", "layer": 15, "minimum": 0.1, "unused": ["v"]},
            {"check": "hole_copper", "layer": 1, "minimum": 0.2},
        ],
    }
    images = {
        15: {"copper": b.edge},
        1: {
            "copper": union_all(
                [pad.copper, box(2.5, 1.5, 2.55, 2.5), box(2.7, 1.7, 3.3, 2.3)]
            )
        },
    }
    result = inspect_layers(b, images, [slot, via], profile)
    assert result["excluded"][0]["objects"] == ["v"]
    assert next(r for r in result["failed"] if r["check"] == "ring")[
        "actual"
    ] == pytest.approx(0.05)
    assert next(
        r
        for r in result["failed"]
        if r["check"] == "hole_copper" and r["objects"] == ["P"]
    )["actual"] == pytest.approx(0.1)
    del profile["rules"][0]["unused"]
    result = inspect_layers(b, images, [slot, via], profile)
    assert any(
        r["check"] == "ring" and r["objects"] == ["v"] and r["actual"] == 0
        for r in result["failed"]
    )


def test_bottom_mask_and_arc_cutout():
    from easyeda_powertoys.design import Pad
    from shapely import Point

    edge = box(0, 0, 10, 10).difference(Point(5, 5).buffer(1))
    p = Pad(
        "D",
        "1",
        "G",
        (2,),
        (6.3, 5),
        box(6.1, 4.9, 6.5, 5.1),
        Polygon(),
        Polygon(),
        False,
    )
    b = CopperBoard([p], [], [], [], edge)
    profile = {
        "id": "test",
        "vendor": "X",
        "source": "https://example.org/spec",
        "revision": "1",
        "service": "pcb",
        "units": "mm",
        "mask": "standard",
        "routing": "mill",
        "finish": "test",
        "layers": {k: {"role": "outer", "oz": 1} for k in b.layers},
        "rules": [
            {"check": "edge", "process": "mill", "layer": 2, "minimum": 0.2},
            {"check": "legend_land", "layer": 2, "minimum": 0.2},
        ],
    }
    r = inspect_layers(
        b, {2: {"copper": p.copper, "silk": box(6.6, 4.9, 6.7, 5.1)}}, [], profile
    )
    assert [row["actual"] for row in r["failed"]] == pytest.approx([0.1, 0.1])


def test_edge_sections_report_local_limit_and_nearest_control():
    copper = union_all([box(x, 1, x + 0.1, 2) for x in (1, 1.2, 6)])
    result = inspect(
        copper,
        [{"check": "edge", "process": "score", "minimum": 0.4}],
        sections={"score": [LineString([(x, 0), (x, 3)]) for x in (0.9, 7)]},
    )
    assert sorted(
        (r["section"], round(r["actual"], 3)) for r in result["evaluated"]
    ) == [(0, 0.1), (0, 0.3), (1, 0.9)]
    assert len(result["failed"]) == 2


def test_final_clear_polarity_section_is_independent_of_electrical_spacing():
    from io import BytesIO
    from zipfile import ZipFile

    from easyeda_powertoys import route_checks
    from easyeda_powertoys.artwork import film_geometry
    from easyeda_powertoys.design import Pad
    from shapely import Point

    archive = BytesIO()
    with ZipFile(archive, "w") as z:
        z.writestr(
            "Gerber_TopLayer.GTL",
            """G04 Layer: TopLayer*
%FSLAX45Y45*%
%MOMM*%
%ADD10R,4.0X0.45*%
%ADD11R,4.0X0.05*%
D10*
X300000Y-112500D03*
%LPC*%
D11*
X300000Y-112500D03*
M02*
""",
        )
    image = film_geometry(archive, "top", "copper")
    tracks = [Trace("S", 1, 0.2, (1, y), (5, y), str(y)) for y in (1, 1.25)]
    pads = []
    for i, (net, y) in enumerate([("S", 1), ("S", 1.25), ("T", 3)]):
        g = Point(1, y).buffer(0.1)
        pads.append(Pad(str(i), "1", net, (1,), (1, y), g, g, Polygon(), False))
    board = CopperBoard(pads, tracks, [], [], box(0, 0, 10, 10))
    r = inspect(
        image,
        [{"check": "gap", "minimum": 0.25, "relation": "same"}],
        tracks=tracks,
        pads=pads,
    )
    (row,) = r["failed"]
    assert row["actual"] == pytest.approx(0.05)
    assert row["points"][0][0] == pytest.approx(3)
    assert route_checks.check_spacing(board, 0.25)["minimum"]["mm"] == pytest.approx(
        1.55
    )


def test_rounded_via_pair_and_intent_exception_preserve_the_witness():
    from easyeda_powertoys.copper import Via
    from shapely import Point

    vias = [Via("G", (x, 2), 0.5, 0.2, name) for x, name in [(2, "a"), (2.55, "b")]]
    g = union_all([Point(v.at).buffer(0.25) for v in vias])
    rules = [
        {"check": "gap", "minimum": 0.1, "pair": ["via", "via"]},
        {"check": "gap", "minimum": 0.2, "pair": ["track", "track"]},
    ]
    result = inspect(g, rules, vias=vias)
    (item,) = result["failed"]
    assert item["actual"] == pytest.approx(0.05)
    assert sorted(item["objects"]) == [["a"], ["b"]]
    why = {
        "check": "gap",
        "layer": 1,
        "objects": item["objects"],
        "reason": "approved coupon",
    }
    result = inspect(g, rules, vias=list(reversed(vias)), exceptions=[why])
    assert not result["failed"]
    assert result["excluded"][0]["points"] == item["points"]
    with pytest.raises(ValueError, match="process identity"):
        inspect(g, [])


def test_plating_filter_without_operations_is_not_a_pass():
    only_unplated = [Drill("npth", False, 0.4, ((1, 1),))]
    result = inspect(
        box(0, 0, 4, 4),
        [{"check": "hole_copper", "minimum": 0.2, "plated": True}],
        drills=only_unplated,
    )
    assert result["status"] == "incomplete"


def test_rule_exception_cannot_hide_another_feature_at_the_same_layer():
    image = union_all([box(1, 1, 2, 2), box(1, 2.05, 2, 3)])
    with pytest.raises(ValueError):
        inspect(
            image,
            [{"check": "gap", "minimum": 0.1}],
            exceptions=[
                {"check": "gap", "layer": 1, "objects": [[], []], "reason": "unmapped"}
            ],
        )


def test_edge_must_be_a_line_and_unmeasurable_layers_stay_incomplete():
    r = inspect(
        box(1, 1, 2, 2),
        [{"check": "edge", "process": "score", "minimum": 0.2}],
        sections={"score": [box(0, 0, 1, 1)]},
    )
    assert r["status"] == "incomplete"


def test_process_requires_complete_population_before_film_review(tmp_path):
    from easyeda_powertoys.inspection import inspect_process
    from test_assembly import saved

    project = saved(tmp_path)
    with pytest.raises(ValueError, match="every designator"):
        inspect_process(
            project.manifest,
            tmp_path / "check",
            tmp_path / "films",
            profile={},
            variant={"name": "test", "parts": {}},
        )


def test_compensation_cannot_create_a_negative_finished_diameter():
    result = inspect(
        box(0, 0, 4, 4),
        [{"check": "finished", "minimum": 0.1, "compensation_mm": 0.5}],
        drills=[Drill("pth", True, 0.4, ((1, 1),))],
    )
    assert result["status"] == "incomplete"
