"""Independent geometric examples. All lengths are mm."""

import pytest
from easyeda_powertoys.copper import CopperBoard, Trace, Via
from easyeda_powertoys.design import Pad
from easyeda_powertoys.inspection import measure, parse
from easyeda_powertoys.measurements import differential_pair
from easyeda_powertoys.stackup import Stackup
from shapely import Point, Polygon, box

POS = (("A", "1"), ("B", "1"))
NEG = (("X", "1"), ("Y", "1"))
TARGET = (0.3, 0.2, 0.01, 0.8)


def pad(ref, x, y, net):
    return Pad(
        ref,
        "1",
        net,
        (1,),
        (x, y),
        Point(x, y).buffer(0.18),
        Polygon(),
        Polygon(),
        False,
    )


def board(offset=0.5):
    return CopperBoard(
        [
            pad("A", 0, 0, "P"),
            pad("B", 10, 0, "P"),
            pad("X", 0, offset, "N"),
            pad("Y", 10, offset, "N"),
        ],
        [
            Trace("P", 1, 0.3, (0, 0), (10, 0), "p"),
            Trace("N", 1, 0.3, (10, offset), (0, offset), "n"),
        ],
        [],
        [],
        box(-1, -1, 11, 5),
        Stackup((1, 2), ("TOP", "BOTTOM"), (0.035, 0.035), (0.93,), "test"),
    )


def args(*opts):
    return parse(
        [
            "m",
            "c",
            "f",
            "--pair",
            "A.1",
            "B.1",
            "X.1",
            "Y.1",
            "--tolerance-mm",
            "0.1",
            *opts,
        ]
    )


def test_equal_length_distant_pair_not_qualified():
    b = board(2)
    old = differential_pair(b, POS, NEG, tolerance=0.1)
    assert old["matched"] and old["parallel_lengths"] == {1: 10}
    result = measure(b, args("--pair-geometry", *map(str, TARGET)))
    assert "pair.geometry" in result["failed"]
    assert result["pair"]["matched"]
    assert result["pair"]["geometry"]["fraction"] == 0
    assert "geometry" not in measure(b, args())["pair"]


def test_unequal_width_and_offset_exceptions_are_located():
    from easyeda_powertoys.quality import pair_geometry

    b = board()
    b.traces[1:] = [
        Trace("N", 1, 0.3, (0, 0.5), (6, 0.5), "a"),
        Trace("N", 1, 0.15, (6, 0.5), (7, 0.5), "neck"),
        Trace("N", 1, 0.3, (7, 0.5), (10, 0.5), "b"),
    ]
    r = pair_geometry(differential_pair(b, POS, NEG, tolerance=0), *TARGET)
    assert r["within"] and r["fraction"] == pytest.approx(0.9)
    for side in ("positive", "negative"):
        assert r[side]["longest_outside_mm"] == pytest.approx(1)
        assert r[side]["qualified_mm"] == pytest.approx(9)
    (neck,) = r["negative"]["width_deviations"]
    assert neck["id"] == "neck" and neck["length_mm"] == 1


def test_overlapping_parallel_projections_do_not_double_count():
    from easyeda_powertoys.quality import pair_geometry

    b = board()
    b.pads[-1] = pad("Y", 0, -0.5, "N")
    b.traces[1:] = [
        Trace("N", 1, 0.3, (0, 0.5), (8, 0.5)),
        Trace("N", 1, 0.3, (8, 0.5), (8, -0.5)),
        Trace("N", 1, 0.3, (8, -0.5), (0, -0.5)),
    ]
    data = pair_geometry(differential_pair(b, POS, NEG, tolerance=10), *TARGET)
    assert data["positive"]["qualified_mm"] == pytest.approx(8)
    assert data["fraction"] == pytest.approx(8 / 17)
    assert not data["within"]


def test_absent_path_is_incomplete_even_with_pour():
    b = board()
    b.traces.pop()
    b.zones.append(("N", 1, box(-0.2, 0.35, 10.2, 0.65)))
    r = measure(b, args("--pair-geometry", *map(str, TARGET)))
    assert "pair.geometry" in r["missing"]
    assert r["pair"]["geometry"]["within"] is None


@pytest.mark.parametrize(
    "vals",
    [
        (0, 0.2, 0.01, 0.8),
        (0.3, 0.2, 0.01, 1.1),
        (0.3, 0.2, 0.01, -0.1),
        (0.3, 0.2, float("nan"), 0.8),
        (0.3, 0.2, 0.2, 0.8),
    ],
)
def test_bad_geometry_thresholds_fail_before_io(vals):
    from easyeda_powertoys.inspection import inspect_design

    with pytest.raises(ValueError):
        inspect_design(
            "m",
            "c",
            "f",
            pair=["A.1", "B.1", "X.1", "Y.1"],
            tolerance_mm=0.1,
            pair_geometry=vals,
        )


def test_rail_and_decoupling_evidence_is_separate():
    from easyeda_powertoys.quality import decoupling, rail_profile

    b = board()
    b.traces.append(Trace("P", 1, 0.15, (3, 0), (3, 2), "stub"))
    b.zones.append(("P", 1, box(1, -0.3, 4, 0.3)))
    b.zones.append(("P", 1, box(3, -0.3, 5, 0.3)))
    b.vias.append(Via("N", (1, 0.5), 0.4, 0.2, "return"))
    profile = rail_profile(b, "P", minimum_width_mm=0.25)
    assert profile["fill_mm2"][1] == pytest.approx(2.4)
    assert profile["narrow_mm"] == 2 and profile["narrow"][0]["id"] == "stub"
    assert profile["length_mm"] == 12
    assert profile["min_width_mm"] == 0.15
    b.pads.append(
        Pad(
            "B",
            "2",
            "N",
            (1,),
            (10, 0.5),
            Point(10, 0.5).buffer(0.18),
            Polygon(),
            Polygon(),
            False,
        )
    )
    link = decoupling(b, ("A", "1"), ("B", "1"), ("B", "2"), reference="N")
    assert link["supply_distance_mm"] == 10 and link["return_via"]["distance_mm"] == 9
    with pytest.raises(ValueError):
        decoupling(b, ("A", "1"), ("X", "1"), ("Y", "1"), reference="N")
    with pytest.raises(ValueError):
        rail_profile(b, "missing")


def test_explicit_route_profile_excludes_unrelated_stubs_and_no_plane_estimate():
    from easyeda_powertoys.quality import route_profile

    b = board()
    b.traces.extend([Trace("P", 1, 0.1, (3, 0), (3, 1), "branch")])
    info = route_profile(b, *POS, minimum_width_mm=0.25)
    assert info["detour"] == pytest.approx(1)
    assert info["trace_squares"] == pytest.approx(10 / 0.3)
    assert info["min_width_mm"] == 0.3 and info["narrow"] == []
    b.traces = b.traces[1:]
    b.zones.append(("P", 1, box(-0.2, -0.2, 10.2, 0.2)))
    info = route_profile(b, *POS, minimum_width_mm=0.25)
    assert info["status"] == "no_explicit_path" and "detour" not in info


def test_routing_profile_locates_corners_without_penalizing_branches():
    from easyeda_powertoys.quality import routing_profile

    tracks = [
        Trace("S", 1, 0.1, (0, 0), (1, 0)),
        Trace("S", 1, 0.1, (1, 0), (2, 0)),
        Trace("S", 1, 0.1, (2, 0), (1.9, 0.1)),
    ]
    report = routing_profile(tracks, shorter_than=0.2)
    assert len(report["short"]) == len(report["acute"]) == len(report["collinear"]) == 1
    tracks.append(Trace("S", 1, 0.1, (2, 0), (3, 0)))
    assert not routing_profile(tracks, shorter_than=0.2)["acute"]


def test_violation_reordering_is_distinct_from_edits_and_duplicate_loss():
    from easyeda_powertoys.copper import violation_delta

    a = {
        "ruleName": "clearance",
        "obj1": "a",
        "position": {"x": 2, "y": 4},
        "globalIndex": "err0",
    }
    b = {**a, "obj1": "b", "globalIndex": "err1"}
    swapped = [{**b, "globalIndex": "err0"}, {**a, "globalIndex": "err1"}]
    assert violation_delta([a, b], swapped) == {
        "reordered_only": True,
        "added": [],
        "removed": [],
    }
    assert not violation_delta([a, b], [a, b])["reordered_only"]
    assert violation_delta([a, a], [a])["removed"] == [a]
    c = {**b, "position": {"x": 2.1, "y": 4}}
    assert violation_delta([a, b], [a, c]) == {
        "reordered_only": False,
        "added": [c],
        "removed": [b],
    }
    assert violation_delta([a], [{**a, "unknown": 1}])["removed"] == [a]


def test_empty_and_ambiguous_decoupling_inputs_are_not_approvals():
    from easyeda_powertoys.quality import decoupling

    b = board()
    b.pads[3] = Pad(
        "B",
        "2",
        "N",
        (1,),
        (10, 0.5),
        Point(10, 0.5).buffer(0.18),
        Polygon(),
        Polygon(),
        False,
    )
    assert (
        decoupling(b, ("A", "1"), ("B", "1"), ("B", "2"), reference="N")["return_via"]
        is None
    )
    b.pads.append(b.pads[-1])
    with pytest.raises(ValueError):
        decoupling(b, ("A", "1"), ("B", "1"), ("B", "2"), reference="N")


def test_geometry_no_pair_error_is_not_an_optional_skip():
    from easyeda_powertoys.inspection import inspect_design

    with pytest.raises(ValueError):
        inspect_design("m", "c", "f", pair_geometry=TARGET)


def test_new_inspection_limits_use_endpoints_and_one_layer_at_a_time():
    b = board()
    b.zones.extend([("P", 1, box(0, -0.3, 10, -0.1)), ("P", 2, box(0, 1, 10, 2))])
    r = measure(
        b,
        args(
            "--maximum-pair-mm",
            "9.9",
            "--minimum-rail-mm2",
            "P",
            "1",
            "2.1",
            "--minimum-rail-mm2",
            "P",
            "2",
            "10",
            "--maximum-acute",
            "0",
        ),
    )
    assert {"pair.length", "rail.P.1"} <= set(r["failed"])
    assert "rail.P.2" not in r["failed"] and r["acute"] == []
    assert r["rails"]["P"]["fill_mm2"][1] == pytest.approx(2)
    assert r["pair"]["longer_mm"] == pytest.approx(10)
    assert "pair.length" not in measure(b, args("--maximum-pair-mm", "10"))["failed"]
    b.traces.pop()
    r = measure(
        b,
        args(
            "--maximum-pair-mm",
            "9",
            "--minimum-rail-mm2",
            "Q",
            "1",
            "1",
            "--minimum-rail-mm2",
            "P",
            "5",
            "1",
            "--courtyard-layer",
            "76",
            "--minimum-courtyard-mm",
            ".1",
        ),
    )
    assert {"pair.length", "rail.Q.1", "rail.P.5", "courtyard"} <= set(r["missing"])


def test_acute_gate_reports_actual_junction():
    b = board()
    b.traces.append(Trace("N", 1, 0.3, (10, 0.5), (9, 1.5), "fold"))
    r = measure(b, args("--maximum-acute", "0"))
    assert "routing.acute" in r["failed"]
    assert r["acute"][0]["angle"] == pytest.approx(45)
    assert "routing.acute" not in measure(b, args("--maximum-acute", "1"))["failed"]


@pytest.mark.parametrize("split", [True, False])
@pytest.mark.parametrize("offset", [0, 5e-9])
def test_acute_branch_is_counted_even_on_an_unsplit_trunk(split, offset):
    from easyeda_powertoys.quality import routing_profile

    b = board()
    if split:
        b.traces[1:] = [
            Trace("N", 1, 0.3, (10, 0.5), (5, 0.5), "right"),
            Trace("N", 1, 0.3, (5, 0.5), (0, 0.5), "left"),
        ]
    b.traces.append(Trace("N", 1, 0.3, (6, 1.5), (5, 0.5 + offset), "spur"))
    result = measure(b, args("--maximum-acute", "0"))
    assert "routing.acute" in result["failed"]
    (hit,) = result["acute"]
    assert (hit["net"], hit["layer"], hit["xy"], hit["degree"]) == ("N", 1, (5, 0.5), 3)
    assert hit["angle"] == pytest.approx(45)
    assert set(hit["primitive_ids"]) == {"spur", "right" if split else "n"}
    assert "routing.acute" not in measure(b, args("--maximum-acute", "1"))["failed"]
    assert measure(b, args())["acute"] == [hit]
    profile = routing_profile(b.traces, shorter_than=0)
    assert profile["acute_junctions"] == [hit]
    assert not profile["acute"] and not profile["collinear"]


def test_right_angle_and_layer_or_net_changes_do_not_create_acute_junctions():
    from easyeda_powertoys.quality import routing_profile

    tracks = [
        Trace("A", 1, 0.2, (0, 0), (4, 0)),
        Trace("A", 1, 0.2, (2, 0), (2, 1)),
        Trace("A", 2, 0.2, (2, 0), (3, 1)),
        Trace("B", 1, 0.2, (2, 0), (1, 1)),
    ]
    profile = routing_profile(tracks, shorter_than=0)
    assert not profile["acute"] and not profile["acute_junctions"]
    tracks[1] = Trace("A", 1, 0.2, (1, -1), (3, 1))
    profile = routing_profile(tracks, shorter_than=0)
    assert len(profile["acute_junctions"]) == 2
    assert all(hit["degree"] == 4 for hit in profile["acute_junctions"])
