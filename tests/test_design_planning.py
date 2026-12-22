"""Small physical examples for the public planning API."""

import json
from copy import deepcopy
from math import dist

import pytest
from easyeda_powertoys import planning as p
from easyeda_powertoys.copper import CopperBoard
from easyeda_powertoys.design import MIL, Design, path_points
from easyeda_powertoys.quality import courtyard_clearance
from shapely import LineString, Point, Polygon, box

RULES = {"width": 0.2, "clearance": 0.1, "edge": 0.15}
GRID = {"layers": (1,), "step": 0.5, "bend_cost": 0.1, **RULES}
VIA = p.ViaSpec(0.5, 0.25)


def board(*, back=False):
    """A and B share a net. C and D occupy the other side of the pair."""
    doc = [
        ({"type": "DOCHEAD"}, {"docType": "PCB", "uuid": "p"}),
        (
            {"type": "POLY", "id": "edge"},
            {"layerId": 11, "path": ["R", 0, 0, 14 / MIL, 12 / MIL, 0, 0]},
        ),
    ]
    lib = [
        ({"type": "DOCHEAD"}, {"docType": "FOOTPRINT", "uuid": "f"}),
        (
            {"type": "POLY", "id": "outline"},
            {
                "layerId": 76,
                "path": ["R", -0.4 / MIL, 0.4 / MIL, 0.8 / MIL, 0.8 / MIL, 0, 0],
            },
        ),
        (
            {"type": "PAD", "id": "land"},
            {
                "num": "1",
                "layerId": 1,
                "centerX": 0,
                "centerY": 0,
                "padAngle": 0,
                "specialPad": [],
                "padOffsetX": 0,
                "padOffsetY": 0,
                "plated": False,
                "hole": {"width": 0},
                "defaultPad": {
                    "padType": "RECT",
                    "width": 0.4 / MIL,
                    "height": 0.4 / MIL,
                },
                "topSolderExpansion": 0,
                "bottomSolderExpansion": 0,
            },
        ),
    ]
    for ref, net, x, y in [
        ("A", "P", 2, 4),
        ("B", "P", 10.17, 4),
        ("C", "N", 2, 5),
        ("D", "N", 10, 5),
        ("E", "G", 3, 9),
        ("F", "G", 11, 9),
    ]:
        doc.append(
            (
                {"type": "COMPONENT", "id": ref},
                {
                    "layerId": 2 if back and ref == "B" else 1,
                    "x": x / MIL,
                    "y": -y / MIL,
                    "locked": False,
                    "angle": 0,
                },
            )
        )
        for key, value in (("Designator", ref), ("Footprint", "f")):
            doc.append(
                (
                    {"type": "ATTR", "id": ref + key},
                    {
                        "parentId": ref,
                        "key": key,
                        "value": value,
                        "keyVisible": False,
                        "valueVisible": False,
                    },
                )
            )
        doc.append(
            (
                {"type": "PAD_NET", "id": json.dumps(["PAD_NET", ref, "1", "land"])},
                {"padNet": net},
            )
        )
    return Design({"p": doc, "f": lib})


def test_route_detours_thin_barrier_and_exact_endpoints_without_mutating_input():
    d = board()
    wall = box(6.21, 0, 6.22, 5)
    d.prohibit(1, wall.exterior.coords, ["TRACK"])
    old = deepcopy(d.docs)
    r = p.route(d, "A.1", "B.1", **GRID)
    wire = LineString(r.legs[0][1])
    assert wire.distance(wall) >= 0.2 - 1e-8
    assert wire.coords[0] == d.pad("A", "1").center
    assert wire.coords[-1] == d.pad("B", "1").center
    assert r.length_mm > 8.17 and r.expanded > 0 and not r.vias
    assert r.legs == p.route(d, "A.1", "B.1", **GRID).legs
    assert (
        d.docs == old
        and len(CopperBoard.plan_geometry(r.design).traces) == len(wire.coords) - 1
    )


def test_route_avoids_independent_internal_cutout():
    d = board()
    d.doc.append(
        (
            {"type": "FILL", "id": "slot"},
            {"layerId": 12, "path": [["CIRCLE", 6 / MIL, -4 / MIL, 1 / MIL]]},
        )
    )
    r = p.route(d, "A.1", "B.1", **GRID)
    assert LineString(r.legs[0][1]).distance(Point(6, 4)) >= 1.24


def test_layer_transition_checks_whole_barrel_and_all_layers():
    d = board(back=True)
    d.prohibit(2, box(0, 0, 5, 12).exterior.coords, ["VIA"])
    d.prohibit(1, box(8, 0, 14, 12).exterior.coords, ["VIA"])
    rules = {**GRID, "layers": (1, 2), "max_vias": 1, "via": VIA, "via_cost": 1}
    r = p.route(d, "A.1", "B.1", **rules)
    assert [l for l, _ in r.legs] == [1, 2]
    assert r.legs[0][1][-1] == r.legs[1][1][0] == r.vias[0]
    assert 5.35 <= r.vias[0][0] <= 7.65 and not r.design.via_keepouts()
    with pytest.raises(ValueError, match="No route"):
        p.route(
            d,
            "A.1",
            "B.1",
            **rules,
            reserved={2: box(4, 0, 8, 12)},
            bounds=(1, 3, 11, 5),
        )


@pytest.mark.parametrize(
    "args,reason",
    [
        ({"max_nodes": 1}, "budget"),
        ({"reserved": {1: box(6, 0, 6.01, 12)}, "bounds": (1, 3, 11, 5)}, "No route"),
        ({"step": float("nan")}, "Invalid"),
        ({"width": True}, "Invalid"),
        ({"max_vias": 1}, "via"),
        ({"layers": [9]}, "layer"),
        ({"bounds": (0, 0, 4, 5)}, "Bounds"),
    ],
)
def test_failed_search_leaves_no_partial_copper(args, reason):
    d = board()
    with pytest.raises(ValueError, match=reason):
        p.route(d, "A.1", "B.1", **{**GRID, **args})
    assert not CopperBoard.plan_geometry(d).traces


def test_pair_oriented_fanouts_and_skew():
    d = board()
    kw = {
        "layer": 1,
        "gap": 0.8,
        "leads": (["A.1"], ["C.1"]),
        "tails": (["B.1"], ["D.1"]),
        **RULES,
    }
    r = p.differential_route(d, ("P", "N"), [(3, 4.5), (9, 4.5)], max_skew=0.17, **kw)
    assert r.lengths_mm == pytest.approx([8.17, 8])
    assert r.minimum_gap_mm == pytest.approx(0.8)
    assert r.paths[0][1] == (3, 4) and r.skew_mm == pytest.approx(0.17)
    with pytest.raises(ValueError, match="skew"):
        p.differential_route(d, ("P", "N"), [(3, 4.5), (9, 4.5)], max_skew=0.16, **kw)
    assert not CopperBoard.plan_geometry(d).traces


def test_pair_bends_stop_at_obstacles_and_bad_fanouts():
    d = board()
    spine = [(4, 3), (6, 3), (7, 4), (9, 4)]
    kw = {"layer": 1, "gap": 0.2, **RULES}
    r = p.differential_route(d, ("P", "N"), spine, **kw)
    assert r.minimum_gap_mm == pytest.approx(0.2)
    with pytest.raises(ValueError, match="Blocked"):
        p.differential_route(d, ("P", "N"), spine, reserved={1: box(5, 2, 6, 3)}, **kw)
    with pytest.raises(ValueError, match="gap"):
        p.differential_route(
            d, ("P", "N"), spine, tails=([(9.5, 4.5)], [(9.5, 3.5)]), **kw
        )
    with pytest.raises(ValueError, match="spine"):
        p.differential_route(d, ("P", "N"), [(3, 4), (7, 7), (7, 4), (3, 7)], **kw)
    with pytest.raises(ValueError, match="net"):
        p.differential_route(d, ("P", "N"), spine, leads=(["C.1"], ()), **kw)


def test_reservations_union_branches_and_endcaps_and_exclude_stitch_sites():
    d = board()
    d.trace("P", 1, 0.2, [(3, 8.3), (5, 8.3)])
    d.trace("P", 1, 0.4, [(5, 8.3), (5, 7)])
    guard = p.return_corridors(d, ["P"], reference_layers={1: 2}, margin=0.1)
    assert set(guard) == {2} and all(
        guard[2].covers(Point(*xy)) for xy in [(2.81, 8.3), (5, 6.71), (5.28, 7.8)]
    )
    kw = {"reference": "G", "layer": 1, "via": VIA, "step": 0.1, "steps": 10, **RULES}
    r = p.stitch_return(d, "E.1", reserved=guard, **kw)
    assert guard[2].distance(Point(r.at)) >= 0.35 and r.at[1] >= 9
    assert dist(r.at, (3, 9)) == pytest.approx(0.6)
    assert r.via_id in r.design.ids and set(r.track_ids) <= r.design.ids
    with pytest.raises(ValueError, match="No legal"):
        p.stitch_return(d, "E.1", reserved={2: box(0, 0, 14, 12)}, **kw)
    for m in ({}, {1: 1}, {1: 7}):
        with pytest.raises(ValueError):
            p.return_corridors(d, ["P"], reference_layers=m, margin=0)
    with pytest.raises(ValueError, match="Every signal"):
        p.return_corridors(d, ["P", "N"], reference_layers={1: 2}, margin=0)


def test_power_strips_union_clip_and_keep_native_refill_pending():
    d = board()
    d.prohibit(1, box(4, 9.4, 6, 10).exterior.coords, ["COPPER"])
    guard = {1: box(7, 8, 8, 8.8)}
    zone = p.power_pour(
        d,
        "G",
        1,
        [(1.2, ["E.1", (8, 9)]), (0.8, [(7, 9), "F.1"])],
        name="feed",
        order=2,
        fineness=0.1,
        edge=0.2,
        reserved=guard,
    )
    polygon = Polygon(path_points(zone.design.doc[-1][1]["path"][0]))
    assert zone.clipped_mm2 == pytest.approx(0.8)
    assert polygon.area == pytest.approx(zone.boundary_mm2)
    assert polygon.intersection(guard[1]).area < 1e-9
    assert not d.needs_repour and zone.design.needs_repour
    assert not zone.design.doc[-1][1]["keepIsland"]


@pytest.mark.parametrize(
    "mask", [box(5, 8, 6, 10), box(5, 8.8, 6, 9.2), box(0, 0, 14, 12)]
)
def test_power_never_fills_holes_drops_islands_or_accepts_no_anchor(mask):
    d = board()
    kw = {"name": "z", "order": 1, "fineness": 0.1, "edge": 0.3}
    with pytest.raises(ValueError, match="boundary"):
        p.power_pour(d, "G", 1, [(1, ["E.1", "F.1"])], reserved={1: mask}, **kw)
    with pytest.raises(ValueError, match="anchor"):
        p.power_pour(d, "G", 1, [(0.5, [(5, 6), (7, 6)])], **kw)
    assert not d.needs_repour


def test_placement_scores_joint_poses_and_checks_fixed_obstacles():
    d = board()
    choices = {
        "E": p.pose_grid(d, "E", dx=[-3, -1, 2, 4], dy=[0], angles=[0, 90]),
        "F": [(7, 9, 0), (9, 9, 0)],
    }
    kw = {
        "movable": {"E", "F"},
        "links": [("E.1", "F.1", 2)],
        "spacing": 0.2,
        "edge": 0.25,
        "courtyard_layer": 76,
    }
    r = p.optimize_placement(d, choices, **kw)
    assert r.score == pytest.approx(4) and r.score < r.original_score
    assert r.poses["E"] == (5, 9, 0) and r.poses["F"] == (7, 9, 0)
    assert r.feasible < r.evaluated and d.pose("E") == pytest.approx((3, 9, 0))
    r = p.optimize_placement(d, choices, reserved={1: box(4, 8, 6, 10)}, **kw)
    assert r.poses["E"] == (7, 9, 0)
    with pytest.raises(ValueError, match="allowlist"):
        p.optimize_placement(d, choices, **{**kw, "movable": {"E"}})
    with pytest.raises(ValueError, match="budget"):
        p.optimize_placement(d, choices, max_combinations=5, **kw)
    d.trace("G", 1, 0.2, ["E.1", "F.1"])
    with pytest.raises(ValueError, match="incident"):
        p.optimize_placement(d, choices, **kw)


def test_courtyard_gates_use_same_side_and_preserve_closest_pairs():
    d = board(back=True)
    d.place({"B": (2, 4, 0)}, movable={"B"})
    result = courtyard_clearance(d, 76, 0.21)
    assert result["minimum"]["refs"] == ["A", "C"]
    assert result["minimum"]["mm"] == pytest.approx(0.2)
    assert not courtyard_clearance(d, 76, 0.2)["conflicts"]


def test_courtyard_inspection_uses_requested_contours_only():
    from easyeda_powertoys.inspection import measure, parse

    d = board()
    copper = CopperBoard.from_design(d, [])

    def inspect(layer, limit):
        return measure(
            copper,
            parse(
                [
                    "m",
                    "c",
                    "f",
                    "--courtyard-layer",
                    str(layer),
                    "--minimum-courtyard-mm",
                    str(limit),
                ]
            ),
            design=d,
        )

    assert "courtyard.spacing" in inspect(76, 0.3)["failed"]
    assert "courtyard.spacing" not in inspect(76, 0.1)["failed"]
    assert "courtyard" in inspect(77, 0.3)["missing"]


def test_rotated_offset_pad_and_opposite_face_are_resolved_in_board_space():
    d = board(back=True)
    d.parts["E"][2][2][1]["centerX"] = 0.25 / MIL
    grid = p.pose_grid(d, "E", dx=[0], dy=[0], angles=[270, 90])
    r = p.optimize_placement(
        d,
        {"E": grid},
        movable={"E"},
        links=[("E.1", "A.1", 1)],
        spacing=0.1,
        edge=0.1,
        courtyard_layer=76,
    )
    assert r.poses["E"][2] == 90
    assert r.score == pytest.approx(
        dist(r.design.pad("E", "1").center, d.pad("A", "1").center)
    )


def test_prohibition_codes_do_not_silently_disappear():
    d = board()
    d.prohibit(2, box(0, 0, 14, 12).exterior.coords, ["VIA"])
    kw = {"reference": "G", "layer": 1, "via": VIA, "step": 0.15, "steps": 7, **RULES}
    d.doc[-1][1]["prohibitType"] = [3]
    with pytest.raises(ValueError, match="No legal"):
        p.stitch_return(d, "E.1", **kw)
    d.doc[-1][1]["prohibitType"] = ["UNKNOWN"]
    with pytest.raises(ValueError, match="prohibition"):
        p.route(d, "A.1", "B.1", **GRID)


def test_installed_skill_recipe_runs_on_a_fresh_plan(tmp_path):
    import runpy

    from easyeda_powertoys import skill_path

    page = (skill_path().parent / "references" / "planning.md").read_text()
    code = page.split("```python\n", 1)[1].split("```", 1)[0]
    script = tmp_path / "recipe.py"
    script.write_text(code)
    namespace = runpy.run_path(str(script))
    original = board()
    zone = namespace["compare"](original)
    plan = CopperBoard.plan_geometry(zone.design)
    assert len(plan.vias) == 1 and {t.net for t in plan.traces} == {"G", "P", "N"}
    assert zone.design.needs_repour and not original.needs_repour


@pytest.mark.parametrize("reverse", [False, True])
def test_sequential_routes_do_not_create_acute_junctions_at_shared_pad(reverse):
    from easyeda_powertoys.quality import routing_profile

    d = board()
    d.trace("G", 1, 0.2, [(3.24, 8.84), "E.1"])
    a, b = ("F.1", "E.1") if reverse else ("E.1", "F.1")
    r = p.route(d, a, b, **GRID)
    traces = CopperBoard.plan_geometry(r.design).traces
    assert not routing_profile(traces, shorter_than=0.1)["acute"]
    assert r.length_mm > 8
    with pytest.raises(ValueError, match="No route"):
        p.route(d, a, b, bounds=(3, 8.99, 11.01, 9.01), **GRID)


def test_via_stub_respects_an_existing_same_net_pad_exit():
    d = board()
    d.trace("G", 1, 0.2, ["E.1", (3, 8)])
    r = p.stitch_return(
        d, "E.1", reference="G", layer=1, via=VIA, step=0.1, steps=10, **RULES
    )
    assert r.at[1] >= 9


@pytest.mark.parametrize("reverse", [False, True])
def test_route_avoids_diagonal_branch_on_middle_of_simplified_leg(reverse):
    from easyeda_powertoys.quality import routing_profile

    d = board()
    d.trace("G", 1, 0.2, [(6.25, 9), (7.25, 8)])
    a, b = ("F.1", "E.1") if reverse else ("E.1", "F.1")
    with pytest.raises(ValueError, match="No route"):
        p.route(d, a, b, bounds=(3, 8.99, 11.01, 9.01), **GRID)
    r = p.route(d, a, b, **GRID)
    assert r.length_mm > 8
    profile = routing_profile(
        CopperBoard.plan_geometry(r.design).traces, shorter_than=0
    )
    assert not profile["acute_junctions"] and not profile["acute"]


def test_route_preserves_orthogonal_tee_between_grid_points():
    d = board()
    d.trace("G", 1, 0.2, [(6.25, 9), (6.25, 8)])
    r = p.route(d, "E.1", "F.1", **GRID)
    assert r.length_mm == pytest.approx(8)


def test_off_grid_dogleg_simplifies_without_crossing_the_reference_reservation():
    d = board()
    d.place({"F": (10.27, 10.19, 0)}, movable={"F"})
    r = p.route(d, "E.1", "F.1", **GRID)
    a, b, c = r.legs[0][1]
    assert abs(b[0] - a[0]) == pytest.approx(abs(b[1] - a[1]))
    assert b[1] == pytest.approx(c[1])
    guard = box(5, 9.9, 6, 11)
    other = p.route(d, "E.1", "F.1", reserved={1: guard}, **GRID)
    assert LineString(other.legs[0][1]).distance(guard) >= 0.2 - 1e-8
