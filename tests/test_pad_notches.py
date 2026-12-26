"""Hand-measured copper outlines in board millimetres."""

from dataclasses import replace
from math import sqrt

import pytest

pytest.importorskip("shapely")
from easyeda_powertoys import inspection, quality
from easyeda_powertoys.copper import (
    CopperBoard,
    CopperEvidenceError,
    PlanGeometry,
    Trace,
    Via,
)
from easyeda_powertoys.design import Pad
from shapely import LineString, Point, Polygon, box, union_all
from shapely.affinity import rotate, translate


def coupon(x=-0.45):
    land = box(-0.5, -0.4, 0.5, 0.4)
    return CopperBoard(
        [
            Pad(
                "J1",
                "2",
                "S",
                (1,),
                (0, 0),
                land,
                land,
                Polygon(),
                False,
                local_id="p2",
            )
        ],
        [
            Trace("S", 1, 0.2, (x - 1, -1), (x, 0), "diag"),
            Trace("S", 1, 0.2, (x, 0), (0, 0), "entry"),
        ],
        [],
        [],
        box(-3, -3, 3, 3),
    )


def test_bend_inside_land_is_one_notch_without_a_centerline_violation():
    b = coupon()
    assert not quality.routing_profile(b.traces, shorter_than=0)["acute_junctions"]
    report = quality.pad_notches(b)
    assert report["preview"] == report["exposed"]
    (hit,) = report["exposed"]
    assert (hit["ref"], hit["pin"], hit["local_id"]) == ("J1", "2", "p2")
    assert (hit["layer"], hit["net"], hit["primitive_ids"]) == (1, "S", ["diag"])
    assert hit["xy"] == pytest.approx((-0.5, -0.05 - sqrt(2) / 10), abs=1e-7)
    assert hit["angle"] == pytest.approx(45)
    assert hit["pad_edge_mm"] == pytest.approx(0.35 - sqrt(2) / 10)
    assert hit["track_edge_mm"] == pytest.approx(0.95 * sqrt(2) - 0.1)
    assert not quality.pad_notches(coupon(-0.8))["exposed"]


def test_plan_does_not_claim_final_copper():
    b = coupon()
    plan = PlanGeometry(b.pads, b.traces, b.vias, b.edge)
    r = quality.pad_notches(plan)
    assert r["evidence"] == "plan" and r["exposed"] is None and len(r["preview"]) == 1
    b._binding = ("native", b._snapshot())
    b.traces.pop()
    with pytest.raises(CopperEvidenceError, match="Stale"):
        quality.pad_notches(b)


@pytest.mark.parametrize("cover", ["fill", "via", "track", "drill", "cutout"])
def test_only_exposed_conductor_edges_count(cover):
    b = coupon()
    mask = box(-0.92, -0.4, -0.4, 0.1)
    if cover == "fill":
        b.zones.append(("S", 1, mask))
    if cover == "via":
        b.vias.append(Via("S", (-0.45, -0.1), 0.5, 0.1, "V"))
    if cover == "track":
        b.traces.append(Trace("S", 1, 0.35, (-0.75, -0.15), (0, -0.15), "wide"))
    if cover == "drill":
        b.pads.append(
            Pad(
                "H",
                "1",
                "",
                (1, 2),
                (-0.5, -0.19),
                Polygon(),
                Polygon(),
                Point(-0.5, -0.19).buffer(0.05),
                False,
            )
        )
    if cover == "cutout":
        b.edge = b.edge.difference(mask)
    report = quality.pad_notches(b)
    if cover in ("fill", "via"):
        assert len(report["preview"]) == 1
    assert report["exposed"] == []


def test_inner_ring_and_holes_in_the_covering_pour():
    b = coupon()
    hole = box(-1, -0.5, -0.2, 0.1)
    b.zones = [("S", 1, box(-2, -2, 2, 2).difference(hole))]
    (hit,) = quality.pad_notches(b)["exposed"]
    assert hit["angle"] == pytest.approx(45)
    assert hit["xy"] == pytest.approx((-0.5, -0.191421356))


def test_separate_locations_tied_tracks_and_a_buried_track():
    b = coupon()
    t = b.traces[0]
    b.traces.extend(
        [
            replace(t, a=t.b, b=t.a, primitive_id="reverse"),
            replace(t, a=(-1.45, 1), primitive_id="upper"),
            Trace("S", 1, 0.05, (-0.45, -0.1), (0, 0), "buried"),
        ]
    )
    hits = quality.pad_notches(b)["exposed"]
    assert [h["primitive_ids"] for h in hits] == [["diag", "reverse"], ["upper"]]
    b.traces.reverse()
    assert quality.pad_notches(b)["exposed"] == hits


def test_same_net_same_layer_only_and_layer_specific_land():
    b = coupon()
    mask = box(-0.92, -0.4, -0.4, 0.1)
    b.zones.extend([("S", 2, mask), ("G", 1, mask)])
    b.pads[0] = replace(
        b.pads[0], layers=(1, 2), layer_shapes=((2, box(-0.2, -0.2, 0.2, 0.2)),)
    )
    (hit,) = quality.pad_notches(b)["exposed"]
    assert hit["layer"] == 1
    b.zones = []
    b.traces = [replace(t, layer=2) for t in b.traces]
    assert not quality.pad_notches(b)["exposed"]
    b.traces = [replace(t, layer=1, net="G") for t in b.traces]
    assert not quality.pad_notches(b)["exposed"]
    b.pads[0] = replace(b.pads[0], net="")
    b.traces = [replace(t, net="") for t in b.traces]
    assert not quality.pad_notches(b)["exposed"]


@pytest.mark.parametrize("segments", [4, 8, 32, 96])
@pytest.mark.parametrize("oblong", [False, True])
def test_curved_lands_use_local_tangents(segments, oblong):
    b = coupon()
    # Horizontal centreline is tangent to the top of the left semicircle.
    core = LineString([(0, 0), (1, 0)]) if oblong else Point(0, 0)
    land = core.buffer(0.5, quad_segs=segments)
    b.pads[0] = replace(b.pads[0], copper=land, center=(0.5 if oblong else 0, 0))
    b.traces = [Trace("S", 1, 0.2, (-1, 0), (0, 0), "radial")]
    assert not quality.pad_notches(b)["preview"]
    b.traces = [Trace("S", 1, 0.2, (-1, 0.5), (0, 0.5), "offset")]
    (hit,) = quality.pad_notches(b)["preview"]
    assert hit["angle"] == pytest.approx(36.86989765, abs=0.05)
    assert hit["xy"] == pytest.approx((-0.3, 0.4), abs=0.02)


def test_oblong_diagonal_and_rotated_pad():
    b = coupon()
    core = LineString([(-0.5, 0), (0.5, 0)])
    b.pads[0] = replace(b.pads[0], copper=rotate(core.buffer(0.4), 90))
    b.traces = [Trace("S", 1, 0.2, (-1.3, -1), (-0.3, 0), "oblique")]
    (hit,) = quality.pad_notches(b)["exposed"]
    assert hit["angle"] == pytest.approx(45)


def test_board_image_uses_its_own_edges_and_design_provenance():
    b = coupon()
    image = union_all(
        [b.pads[0].copper, LineString([(-1.45, -1), (-0.45, 0), (0, 0)]).buffer(0.1)]
    )
    moved = translate(image, xoff=0.0008)
    (hit,) = quality.artwork_pad_notches(b, 1, moved)
    assert hit["xy"] == pytest.approx((-0.4992, -0.191421356))
    assert hit["primitive_ids"] == ["diag"]
    assert not quality.artwork_pad_notches(b, 1, moved, match_tolerance_mm=0.0001)
    assert not quality.artwork_pad_notches(b, 2, image)
    assert not quality.artwork_pad_notches(
        b, 1, image.union(box(-0.92, -0.4, -0.4, 0.1))
    )


def test_inspection_gate_is_independent_from_centerline_limit():
    b = coupon()

    def assess(*args):
        return inspection.measure(
            b, inspection.parse(["m", "c", "f", "--maximum-acute", "0", *args])
        )

    r = assess()
    assert r["acute"] == [] and len(r["pad_notches"]["exposed"]) == 1
    assert "routing.pad_notches" not in r["failed"]
    assert "routing.pad_notches" in assess("--maximum-pad-notches", "0")["failed"]
    b.zones.append(("S", 1, box(-0.92, -0.4, -0.4, 0.1)))
    r = assess("--maximum-pad-notches", "0")
    assert r["pad_notches"]["preview"] and "routing.pad_notches" not in r["failed"]


@pytest.mark.parametrize("segments", [4, 8, 48, 96])
def test_scaled_and_rotated_land_preserves_elliptical_tangent(segments):
    from math import atan2, degrees

    from shapely.affinity import scale

    b = coupon()
    land = scale(Point(0, 0).buffer(0.5, quad_segs=segments), 2, 1)

    def turn(g):
        return rotate(g, 31, origin=(0, 0))

    b.pads[0] = replace(b.pads[0], copper=turn(land))
    a, z = turn(LineString([(-2, 0.5), (0, 0.5)])).coords
    b.traces = [Trace("S", 1, 0.2, a, z, "offset")]
    (hit,) = quality.pad_notches(b)["exposed"]
    assert hit["angle"] == pytest.approx(degrees(atan2(0.3, 0.8)), abs=0.05)


def test_rounded_corner_and_trace_cap_tangents():
    b = coupon()
    # Rounded upper left corner at (-0.3, 0.2). The lower stroke edge is
    # 0.16 mm above the centre of the 0.2 mm corner arc.
    b.pads[0] = replace(
        b.pads[0], copper=box(-0.3, -0.2, 0.3, 0.2).buffer(0.2, quad_segs=8)
    )
    b.traces = [Trace("S", 1, 0.2, (-1, 0.46), (-0.3, 0.46), "corner")]
    # The cap leaves another gap against the flat, 0.06 mm below its centre.
    hits = quality.pad_notches(b)["exposed"]
    assert [h["angle"] for h in hits] == pytest.approx([36.86989765, 53.13010235])
    b = coupon()
    # A grazing round cap creates two distinct empty wedges against the flat.
    b.traces = [Trace("S", 1, 0.2, (-1, 0), (-0.58, 0), "cap")]
    hits = quality.pad_notches(b)["exposed"]
    assert [h["angle"] for h in hits] == pytest.approx([36.86989765] * 2)


def test_tolerance_and_unrelated_geometry():
    from math import radians, tan

    b = coupon()
    b.traces = [Trace("S", 1, 0.2, (-1, tan(radians(0.005))), (0, 0), "almost")]
    assert not quality.pad_notches(b)["preview"]
    (hit,) = quality.pad_notches(b, angle_tolerance_deg=0.001)["preview"]
    assert hit["angle"] == pytest.approx(89.995)
    b.traces = [
        Trace("S", 1, 0.2, (-2, -1), (-2, 1), "a"),
        Trace("S", 1, 0.2, (-2, 1), (-1, 0), "b"),
    ]
    assert quality.routing_profile(b.traces, shorter_than=0)["acute_junctions"]
    assert not quality.pad_notches(b)["exposed"]
    for opt in [
        {"angle_tolerance_deg": -1},
        {"angle_tolerance_deg": 45},
        {"match_tolerance_mm": True},
        {"match_tolerance_mm": float("nan")},
    ]:
        with pytest.raises(ValueError):
            quality.pad_notches(b, **opt)


def test_no_match_from_a_pad_at_only_the_vertex_or_a_different_net():
    b = coupon()
    image = union_all(
        [b.pads[0].copper, LineString([(-1.45, -1), (-0.45, 0), (0, 0)]).buffer(0.1)]
    )
    b.pads[0] = replace(b.pads[0], net="G")
    b.traces.append(Trace("G", 1, 0.2, (1, 1), (2, 1), "other"))
    b.pads.append(replace(b.pads[0], net="S", ref="X", copper=box(1, 1, 2, 2)))
    assert not quality.artwork_pad_notches(b, 1, image)
    b.pads[1] = replace(b.pads[1], copper=Point(-0.4, -0.05 - sqrt(2) / 10).buffer(0.1))
    assert not quality.artwork_pad_notches(b, 1, image)


def test_pad_notches_on_a_physical_inner_layer_respect_unused_via_lands():
    from easyeda_powertoys.stackup import Stackup

    b = coupon()
    b.stackup = Stackup(
        (1, 15, 16, 2),
        ("TOP", "SIGNAL", "SIGNAL", "BOTTOM"),
        (0.035,) * 4,
        (0.4, 0.6, 0.4),
        "test",
    )
    b.traces = [replace(t, layer=15) for t in b.traces]
    b.pads = [replace(b.pads[0], layers=b.layers)]
    b.vias = [Via("S", (-0.45, -0.1), 0.5, 0.1, "blind", (15,))]
    (hit,) = quality.pad_notches(b)["exposed"]
    assert hit["layer"] == 15
    b.vias[0] = replace(b.vias[0], unused=())
    assert not quality.pad_notches(b)["exposed"]


def test_real_gerber_flashes_dark_and_clear_polarity():
    pytest.importorskip("gerbonara")
    from easyeda_powertoys.artwork import gerber_geometry
    from gerbonara import GerberFile

    b = coupon()
    text = """G04 Pad to trace*
%FSLAX45Y45*%
%MOMM*%
%ADD10R,1X0.8*%
%ADD11C,0.2*%
%ADD12R,0.52X0.5*%
D10*
X0Y0D03*
D11*
X-145000Y100000D02*
X-45000Y0D01*
X0Y0D01*
"""

    def measure(extra):
        image = gerber_geometry(GerberFile.from_string(text + extra + "M02*\n"))
        return quality.artwork_pad_notches(b, 1, image)

    fill = "D12*\nX-66000Y15000D03*\n"
    (hit,) = measure("")
    assert hit["angle"] == pytest.approx(45)
    assert hit["xy"] == pytest.approx((-0.5, -0.191421356))
    assert not measure(fill)
    assert not measure(fill + "%LPC*%\n" + fill)


def test_preview_stays_identical_when_a_via_drill_cuts_the_notch():
    b = coupon()
    b.vias = [Via("S", (-0.5, -0.19), 0.3, 0.1, "v")]
    plan = PlanGeometry(b.pads, b.traces, b.vias, b.edge)
    preview = quality.pad_notches(plan)["preview"]
    result = quality.pad_notches(b)
    assert (
        len(preview) == 1 and result["preview"] == preview and result["exposed"] == []
    )


def test_octagonal_land_keeps_flat_facets():
    b = coupon()
    b.pads[0] = replace(b.pads[0], copper=Point(0, 0).buffer(0.5, quad_segs=2))
    b.traces = [Trace("S", 1, 0.2, (-1, 0.5), (0, 0.5), "offset")]
    (hit,) = quality.pad_notches(b)["exposed"]
    assert hit["angle"] == pytest.approx(22.5)


def test_default_warning_and_explicit_limit(monkeypatch, tmp_path):
    from types import SimpleNamespace

    board = coupon()
    # Terminate the far end so an open trace cannot fail the bundle.
    start = board.traces[0].a
    board.pads.append(
        replace(board.pads[0], ref="J2", center=start, copper=Point(start).buffer(0.2))
    )
    check = tmp_path / "check.json"
    check.write_text("{}")
    project = SimpleNamespace(files={}, digest="test")
    monkeypatch.setattr(inspection.Project, "read", lambda path: project)
    monkeypatch.setattr(inspection, "inventory", lambda path: {})
    monkeypatch.setattr(inspection, "read_check", lambda path, project: {})
    monkeypatch.setattr(inspection, "inspect_native", lambda result, proof: None)
    monkeypatch.setattr(inspection, "inspect_films", lambda *args, **kw: None)
    monkeypatch.setattr(CopperBoard, "from_project", lambda project, evidence: board)

    def inspect(**options):
        return inspection.inspect_design(
            tmp_path / "m", check, tmp_path / "f", maximum_acute=0, **options
        )

    assert inspect()["warnings"] == ["routing.pad_notches"]
    assert inspect(maximum_pad_notches=0)["failed"] == ["routing.pad_notches"]
    report = inspect(maximum_pad_notches=1)
    assert report["warnings"] == report["failed"] == []
    board.zones.append(("S", 1, box(-0.92, -0.4, -0.4, 0.1)))
    assert not inspect()["warnings"]


@pytest.mark.parametrize("radius", [0.2, 0.5, 1.0])
@pytest.mark.parametrize("offset", [0, 0.8, 0.99])
def test_independent_round_flash_and_cap_with_short_chords(radius, offset):
    b = coupon()
    # A film and a design may sample the same curved edge differently.
    # Near tangency both incident chords can be inside the match tolerance.
    center = Point(0, 0)
    y = radius * offset + 0.1 if offset else 0
    line = LineString([(-2, y), (0, y)])
    b.pads[0] = replace(b.pads[0], copper=center.buffer(radius, quad_segs=48))
    b.traces = [Trace("S", 1, 0.2, *line.coords, "approach")]
    image = center.buffer(radius, quad_segs=64).union(line.buffer(0.1, quad_segs=64))
    actual = quality.artwork_pad_notches(b, 1, image)
    design = quality.pad_notches(b)["exposed"]
    assert bool(design) == bool(offset)
    assert [h["angle"] for h in actual] == pytest.approx(
        [h["angle"] for h in design], abs=0.01
    )
