"""Analytic SDK11 measurements. Distances in mm."""

import pytest
from easyeda_powertoys.copper import CopperBoard, Trace, Via
from easyeda_powertoys.design import Pad
from easyeda_powertoys.geometry import reference_details
from easyeda_powertoys.measurements import (
    differential_pair,
    layer_lengths,
    matched_lengths,
    path_details,
    trace_path,
)
from easyeda_powertoys.stackup import Stackup
from shapely import Point, Polygon, box

STACK = Stackup(
    (1, 15, 16, 2),
    ("TOP", "PLANE", "SIGNAL", "BOTTOM"),
    (0.04,) * 4,
    (0.1, 0.8, 0.2),
    "LAYER_PHYS",
)
POS = (("A", "1"), ("B", "1"))
NEG = (("X", "1"), ("Y", "1"))


def land(ref, x, y=0, layer=1, net="P"):
    return Pad(
        ref,
        "1",
        net,
        (layer,),
        (x, y),
        Point(x, y).buffer(0.3),
        Polygon(),
        Polygon(),
        False,
    )


@pytest.fixture
def board():
    return CopperBoard(
        [
            land("A", 0),
            land("B", 10),
            land("X", 0, 1, net="N"),
            land("Y", 11, 1, net="N"),
        ],
        [
            Trace("P", 1, 0.2, (0, 0), (10, 0), "p"),
            Trace("N", 1, 0.4, (11, 1), (0, 1), "n"),
        ],
        [],
        [],
        box(-3, -3, 15, 4),
        STACK,
    )


def test_net_and_path_lengths_are_different(board):
    board.pads[1] = land("B", 6, 2, 16)
    board.traces.extend(
        [
            Trace("P", 2, 0.2, (6, 0), (7, 0), "branch"),
            Trace("P", 16, 0.2, (6, 0), (6, 2), "inner"),
        ]
    )
    board.vias.append(Via("P", (6, 0), 0.6, 0.2, "v", unused=(15,)))
    lengths = layer_lengths(board, "P")
    assert list(lengths) == [1, 16, 2]
    assert lengths == {1: 10, 16: 2, 2: 1}
    path = path_details(board, *POS[::-1])
    assert path["layers"] == {1: 6, 16: 2}
    assert path["vertical"] == pytest.approx(0.98)
    assert path["estimated"] == pytest.approx(8.98)
    (via,) = path["via_steps"]
    assert (via["primitive_id"], via["xy"], via["from_layer"], via["to_layer"]) == (
        "v",
        (6, 0),
        16,
        1,
    )
    assert via["physical"] == pytest.approx(0.98)
    assert path["source"] == "LAYER_PHYS"
    assert path["evidence"] == "supplied"
    override = path_details(board, *POS, via_length=1.5)
    assert override["estimated"] == 9.5 and override["source"] == "caller"
    assert override["via_steps"][0]["physical"] == pytest.approx(0.98)


@pytest.mark.parametrize("x", [5, 10])
def test_same_layer_crossing_and_t_split(board, x):
    board.pads[1] = land("B", x, 2)
    board.traces.append(Trace("P", 1, 0.3, (x, -1), (x, 2), "branch"))
    report = path_details(board, *POS)
    assert report["estimated"] == x + 2
    assert [t.primitive_id for t in report["segments"]] == ["p", "branch"]
    assert report["segments"][0].b == (x, 0)
    assert report["segments"][1].a == (x, 0)


def test_anchor_stubs_do_not_inflate_track_lengths(board):
    board.pads[1] = land("B", 10.2)
    report = path_details(board, *POS)
    assert report["layers"] == {1: 10}
    assert report["pad_links"] == pytest.approx(0.2)
    assert report["estimated"] == pytest.approx(10.2)


def test_plane_shortcuts_never_count_as_explicit_routes(board):
    board.zones.append(("P", 1, box(-1, -1, 11, 1)))
    board.traces.pop(0)
    assert trace_path(board, *POS) is None
    report = matched_lengths(board, {"p": POS, "n": NEG}, tolerance=2)
    assert report["matched"] is None and report["skew"] is None
    assert report["paths"]["p"]["status"] == "no_explicit_path"
    assert report["paths"]["p"]["endpoints"] == POS
    assert report["paths"]["p"]["centers"] == ((0, 0), (10, 0))


def test_insulating_cut_is_not_a_route(board):
    hole = Point(4, 0).buffer(0.4)
    board.pads.append(
        Pad("MH", "1", "", board.layers, (4, 0), Polygon(), Polygon(), hole, False)
    )
    assert trace_path(board, *POS) is None
    assert trace_path(board, *NEG)["estimated"] == 11


def test_match_and_parallel_sections(board):
    report = differential_pair(board, POS, NEG, tolerance=0.5)
    assert report["skew"] == 1 and report["matched"] is False
    assert report["tolerance"] == 0.5 and report["source"] == "caller"
    (part,) = report["sections"]
    assert (part["layer"], part["first"], part["second"], part["a"], part["b"]) == (
        1,
        "p",
        "n",
        (0, 0),
        (10, 0),
    )
    assert part["gap"] == pytest.approx(0.7)
    assert matched_lengths(board, {"x": POS, "y": NEG}, tolerance=1)["matched"] is True
    with pytest.raises(ValueError, match="distinct"):
        differential_pair(board, POS, POS[::-1], tolerance=0)
    with pytest.raises(ValueError, match="tolerance"):
        differential_pair(board, POS, NEG, tolerance=float("nan"))


def test_reference_slot_and_unresolved_layer(board):
    board.zones.extend([("G", 15, box(-1, -1, 4, 1)), ("G", 15, box(6, -1, 12, 1))])
    board.pour_ids = ("left", "right")
    with pytest.raises(ValueError, match="reference layer"):
        reference_details(board, board.traces, "G")
    target = reference_details(board, board.traces[:1], "G", reference_layers={1: 15})[
        1
    ]
    assert target["status"] == "gap" and target["reference_layer"] == 15
    assert target["missing_length"] == pytest.approx(2)
    assert target["missing_area"] == pytest.approx(0.4)
    assert target["evidence"] == "supplied" and target["source"] == "caller"
    assert target["reference_ids"] == ("left", "right")
    (gap,) = target["gaps"]
    assert gap["bounds"] == pytest.approx((4, -0.1, 6, 0.1))
    assert gap["trace_ids"] == ("p",) and gap["xy"] == pytest.approx((5, 0))
    empty = reference_details(board, board.traces[:1], "G", reference_layers={1: 16})[1]
    assert empty["status"] == "no_reference_metal" and empty["missing_length"] == 10
    board.zones.append(("G", 16, box(-1, -1, 12, 1)))
    board.pour_ids += ("whole",)
    whole = reference_details(board, board.traces[:1], "G", reference_layers={1: 16})[1]
    assert whole["status"] == "covered" and whole["gaps"] == []


def test_overlapping_parallel_projections_are_counted_once(board):
    board.traces[1:] = [
        Trace("N", 1, 0.4, (0, 1), (11, 1), "forward"),
        Trace("N", 1, 0.4, (11, 1), (11, 2), "turn"),
        Trace("N", 1, 0.4, (11, 2), (0, 2), "back"),
    ]
    board.pads[3] = land("Y", 0, 2, net="N")
    result = differential_pair(board, POS, NEG, tolerance=1)
    assert len(result["sections"]) == 2
    assert result["parallel_lengths"] == {1: 10}


def test_edge_cut_and_partial_notch(board):
    board.edge = board.edge.difference(box(3, -1, 4, 1))
    assert trace_path(board, *POS) is None
    board.edge = box(-3, -3, 15, 4).difference(box(3, -1, 4, 0.05))
    assert trace_path(board, *POS)["estimated"] == 10


def test_override_does_not_create_physical_stack_evidence(board):
    board.stackup = None
    board.pads[1] = land("B", 10, 0, 2)
    board.vias = [Via("P", (10, 0), 0.6, 0.2, "v")]
    with pytest.raises(ValueError, match="stackup"):
        path_details(board, *POS)
    estimate = path_details(board, *POS, via_length=1.1)
    assert estimate["source"] == "caller" and estimate["estimated"] == pytest.approx(
        11.1
    )
    assert estimate["stackup_source"] is None
    assert estimate["via_steps"][0]["physical"] is None
    assert "via_separation" in estimate["uncovered"]


def test_unfilled_plan_does_not_imply_observed_coverage(board):
    from easyeda_powertoys.copper import PlanGeometry

    plan = PlanGeometry(board.pads, board.traces, board.vias, board.edge)
    with pytest.raises(ValueError, match="plan"):
        reference_details(plan, plan.traces, "G")
    with pytest.raises(ValueError, match="plan"):
        path_details(plan, *POS)


def test_through_via_counts_once_across_unused_intermediate_stops(board):
    board.pads[1] = land("B", 10, layer=2)
    board.traces[:] = [
        Trace("P", 1, 0.2, (0, 0), (4, 0), "top"),
        Trace("P", 2, 0.2, (4, 0), (10, 0), "bottom"),
    ]
    board.vias.append(Via("P", (4, 0), 0.6, 0.2, "through"))
    path = path_details(board, *POS)
    assert path["vias"] == 1
    (step,) = path["via_steps"]
    assert (step["primitive_id"], step["from_layer"], step["to_layer"]) == (
        "through",
        1,
        2,
    )
    assert path["vertical"] == pytest.approx(1.22)
    assert path["estimated"] == pytest.approx(11.22)


def test_only_explicitly_selected_intermediate_land_can_link_trace_ends(board):
    from easyeda_powertoys.measurements import path_through_pad

    board.pads.append(land("C", 5))
    board.traces = [
        Trace("P", 1, 0.16, (0, 0), (4.8, 0), "left"),
        Trace("P", 1, 0.16, (5.2, 0), (10, 0), "right"),
    ]
    assert path_details(board, *POS)["status"] == "no_explicit_path"
    m = path_through_pad(board, *POS, through=("C", "1"))
    assert m["status"] == "estimated" and m["estimated"] == pytest.approx(10)
    assert m["bridge_mm"] == pytest.approx(0.4)
    assert m["layer"] == 1 and m["vias"] == 0
    assert path_details(board, *POS)["status"] == "no_explicit_path"
    with pytest.raises(ValueError):
        path_through_pad(board, *POS, through=POS[0])
    with pytest.raises(ValueError):
        path_through_pad(board, *POS, through=NEG[0])
    board.edge = board.edge.difference(box(4.98, -0.5, 5.02, 0.5))
    assert path_through_pad(board, *POS, through=("C", "1"))["status"] == "unresolved"


def test_intermediate_pad_estimate_rejects_drills_and_plane_shortcuts(board):
    from easyeda_powertoys.measurements import path_through_pad

    board.pads.append(land("C", 5))
    board.traces = [
        Trace("P", 1, 0.16, (0, 0), (4.8, 0), "left"),
        Trace("P", 1, 0.16, (5.2, 0), (10, 0), "right"),
    ]
    board.vias.append(Via("P", (5, 0), 0.25, 0.1, "barrel"))
    detail = path_through_pad(board, *POS, through=("C", "1"))
    assert detail["status"] == "unresolved" and "estimated" not in detail
    board.vias.clear()
    board.traces.pop()
    board.zones.append(("P", 1, box(4, -1, 11, 1)))
    assert path_through_pad(board, *POS, through=("C", "1"))["status"] == "unresolved"
