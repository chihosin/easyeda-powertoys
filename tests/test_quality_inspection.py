"""Hand-calculated routing, thermal and hardware controls."""

from math import sqrt

import pytest

pytest.importorskip("shapely")
from easyeda_powertoys import quality
from easyeda_powertoys.copper import CopperBoard, Trace, Via
from easyeda_powertoys.design import Pad
from shapely import Point, Polygon, box, union_all


def pad(ref, pin, net, x, y, width=0.2):
    g = box(x - width / 2, y - width / 2, x + width / 2, y + width / 2)
    return Pad(ref, pin, net, (1,), (x, y), g, g, Polygon(), False)


def fixture():
    return CopperBoard(
        [
            pad("U1", "1", "V", 1, 1),
            pad("C1", "1", "V", 2, 1),
            pad("C1", "2", "G", 2, 2),
        ],
        [
            Trace("V", 1, 0.15, (1, 1), (2, 1), "supply"),
            Trace("G", 1, 0.15, (2, 2), (2, 5), "return"),
        ],
        [Via("G", (2.5, 2), 0.4, 0.2, "near"), Via("G", (2, 5), 0.4, 0.2, "far")],
        [("G", 2, box(1, 1, 4, 6))],
        box(0, 0, 6, 7),
    )


def test_overlaps_and_true_via_contacts():
    b = fixture()
    b.traces.extend(
        [
            Trace("V", 1, 0.15, (2, 1), (1, 1), "reverse"),
            Trace("V", 1, 0.1, (1.5, 1), (2, 1), "nested"),
        ]
    )
    result = quality.route_inventory(b)
    assert sorted(len(x["objects"]) for x in result["overlaps"]) == [2, 3]
    assert [v["layers"] for v in result["vias"]] == [[1, 2], [2]]
    assert not result["audit"]["open_ends"]
    assert result["vias"][0]["id"] == "far"
    assert result["vias"][1]["status"] == "one_sided"


def test_return_rank_excludes_plane_shortcut():
    b = fixture()
    a = {
        "load": ("U1", "1"),
        "supply": ("C1", "1"),
        "ground": ("C1", "2"),
        "net": "V",
        "reference": "G",
        "layer": 2,
        "loop": [(0, 0), (2, 0), (2, 3), (0, 3), (0, 0)],
    }

    def measure():
        return quality.bypass_paths(b, [a], fitted={"U1", "C1"}, via_length=1.6)[
            "evaluated"
        ][0]

    result = measure()
    assert result["nearest_mm"] == 0.5
    assert [(r["id"], r["length_mm"]) for r in result["first"]] == [("far", 3)]
    assert result["loop_mm2"] == 6
    b.traces.append(Trace("G", 1, 0.12, (2, 2), (2.5, 2), "shorter"))
    assert measure()["first"][0]["id"] == "near"
    b.zones = []
    assert measure()["loop_mm2"] is None


def test_fastener_hex_and_exposure():
    b = CopperBoard(
        [pad("J", "1", "S", 2.95, 0)],
        [],
        [],
        [],
        box(-5, -5, 5, 5).difference(Point(0, 0).buffer(0.5)),
    )

    def inspect(angle):
        spec = {
            "hole": "cutout:0",
            "layer": 1,
            "across_flats": 5,
            "rotation": angle,
            "allowed": [],
            "tolerance": 0,
        }
        return quality.mounting_clearance(b, [spec], masks={1: box(2, -1, 4, 1)})[
            "evaluated"
        ][0]

    assert inspect(0)["radius_mm"] == pytest.approx(5 / sqrt(3))
    assert inspect(0)["status"] == "failed"
    assert inspect(30)["clearance_mm"] == pytest.approx(0.35)
    assert inspect(None)["exposed"]
    assert inspect((-15, 15))["exposed"]
    assert inspect((28, 32))["clearance_mm"] > 0.29
    assert inspect((60, 120))["exposed"]
    with pytest.raises(ValueError):
        inspect((15, -15))


def test_body_gap_and_axis():
    edge = {"score": [(0, 0), (10, 0)]}

    def row(gap, axis):
        body = {
            "ref": "C1",
            "layer": 1,
            "shape": box(1, gap, 3, gap + 1),
            "axis": axis,
            "kind": "MLCC",
            "source": "drawing",
        }
        return quality.body_clearance([body], edge, minimum=2.5)["evaluated"][0]

    assert row(2.49, (1, 0))["status"] == "failed"
    assert row(2.5, (1, 0))["angle_deg"] == 0
    assert row(2.51, (0, 1))["angle_deg"] == 90


def test_spokes_are_measured_from_connected_pour():
    land = pad("R1", "1", "G", 2, 2, 1)
    bars = [
        box(1.95, 2, 2.05, 3),
        box(1.95, 1, 2.05, 2),
        box(1, 1.95, 2, 2.05),
        box(2, 1.95, 3, 2.05),
    ]
    outside = box(0, 0, 4, 4).difference(box(1.2, 1.2, 2.8, 2.8))
    for n in (4, 3):
        b = CopperBoard(
            [land],
            [],
            [],
            [("G", 1, union_all([outside, *bars[:n]]))],
            box(-1, -1, 5, 5),
        )
        result = quality.pad_connections(
            b, [{"pad": "R1.1", "layer": 1, "gap": 0.3, "spokes": 4}], window=1
        )
        row = result["evaluated"][0]
        assert row["spokes"] == n
        assert row["width_mm"] == pytest.approx(0.1)
        assert bool(result["failed"]) == (n == 3)


def test_overlapping_runs_suppress_numeric_noise_only():
    b = fixture()
    b.traces.append(Trace("V", 1, 0.15, (1.999999984, 1), (3, 1), "next"))
    result = quality.route_inventory(b)
    assert not result["overlaps"]
    assert [r[-1] for r in result["branches"]] == [(3, 1)]


@pytest.mark.parametrize("extent,ratio", [(1, 0.5), (3, 0)])
def test_connected_window_area_excludes_other_net(extent, ratio):
    lands = [pad("R1", "1", "V", 2, 2, 1), pad("R1", "2", "G", 12, 2, 1)]
    board = CopperBoard(
        lands,
        [],
        [],
        [
            ("V", 1, box(2, 1.5, 5.5, 2.5)),
            ("G", 1, box(12, 1.5, 12.5 + extent, 2.5)),
            ("S", 1, box(2, 3, 3, 4)),
        ],
        box(0, 0, 20, 8),
    )
    requests = [{"pad": f"R1.{n}", "layer": 1, "gap": 0.2} for n in (1, 2)]
    r = quality.pad_connections(board, requests, window=4, pairs=[("R1.1", "R1.2", 1)])
    assert r["evaluated"][0]["ratio"] == pytest.approx(ratio)


def test_orbit_nominal_rims_and_identity(tmp_path):
    from pathlib import Path
    from runpy import run_path

    from easyeda_powertoys import Project

    source = Path(__file__).parents[1] / "examples/orbit.py"
    path = run_path(str(source))["make_project"](tmp_path / "orbit")
    project = Project.read(path)
    measurements = quality.mounting_clearance(CopperBoard.from_project(project))
    for layer, distance in ((1, 1.2723), (2, 0.1423)):
        hits = [r for r in measurements["evaluated"] if r["layer"] == layer]
        assert len({r["hole"] for r in hits}) == 4
        assert all(
            r["nominal"] and abs(r["clearance_mm"] - distance) < 0.001 for r in hits
        )
    assert Project.read(path).files == project.files


def test_route_cycle_load_and_retained_via_evidence():
    b = fixture()
    b.traces.extend(
        [
            Trace("V", 1, 0.15, a, c, name)
            for a, c, name in [
                ((2, 1), (2, 0.4), "out"),
                ((2, 0.4), (1, 0.4), "parallel"),
                ((1, 0.4), (1, 1), "in"),
            ]
        ]
    )
    b.vias.append(Via("G", (5, 6), 0.35, 0.16, "spare"))
    result = quality.route_inventory(b)
    assert result["cycles"][0]["terminals"] == ["C1.1", "U1.1"]
    assert result["cycles"][0]["area_mm2"] == pytest.approx(0.6)
    assert result["vias"][-1]["status"] == "unused"
    assert result["vias"][0]["retained_layers"] == [1, 2]
    old = union_all([g for n, l, g, _, kind in b.conductors() if n == "V" and l == 1])
    b.traces.append(Trace("V", 1, 0.1, (1, 1), (2, 1), "contained"))
    assert old.equals(
        union_all([g for n, l, g, _, kind in b.conductors() if n == "V" and l == 1])
    )
    b.traces.append(Trace("V", 2, 0.2, (1, 1), (2, 1), "opposite"))
    b.traces.append(Trace("X", 1, 0.2, (1, 1), (2, 1), "short"))
    result = quality.route_inventory(b)
    assert len(result["overlaps"]) == 1 and result["audit"]["shorts"]
    assert result["overlaps"][0]["width_by_id"] == {"supply": 0.15, "contained": 0.1}
    b.pads = []
    assert not quality.route_inventory(b)["cycles"][0]["terminals"]


def test_explicit_returns_ties_ambiguous_planes_and_loop():
    b = fixture()
    assignment = {
        "load": "U1.1",
        "supply": "C1.1",
        "ground": "C1.2",
        "net": "V",
        "reference": "G",
        "layer": 2,
    }
    b.vias.append(Via("G", (5, 2), 0.4, 0.2, "other"))
    b.traces.append(Trace("G", 1, 0.15, (2, 2), (5, 2), "second"))
    b.zones = [("G", 2, box(1, 1, 5.5, 6))]

    def row(**kwargs):
        return quality.bypass_paths(
            b, [dict(assignment, **kwargs)], fitted={"U1", "C1"}, via_length=1.6
        )["evaluated"][0]

    assert [v["id"] for v in row()["first"]] == ["near"]
    b.vias.pop(0)
    assert {v["id"] for v in row()["first"]} == {"far", "other"}
    assert row(loop=[(0, 0), (1, 1), (1, 0), (0, 1), (0, 0)])["status"] == "unresolved"
    b.zones[0] = ("G", 2, b.zones[0][2].difference(box(3, 0, 3.1, 7)))
    assert row()["status"] == "unresolved"
    assert [v["id"] for v in row(anchor=(2, 4))["first"]] == ["far"]
    assert row(plane="missing")["first"] == []


def test_washer_sweep_both_faces_permitted_and_foreign():
    from dataclasses import replace

    chassis = pad("H", "1", "G", 1, 0)
    other = pad("J", "1", "S", 2.3, 0)
    lower = replace(
        other, ref="J2", layers=(2,), center=(3, 0), copper=box(2.9, -0.1, 3.1, 0.1)
    )
    b = CopperBoard(
        [chassis, other, lower],
        [],
        [],
        [],
        box(-5, -5, 5, 5).difference(Point(0, 0).buffer(0.5)),
    )
    spec = {
        "hole": "cutout:0",
        "diameter": 4,
        "inner_diameter": 1.4,
        "offset": (0.1, 0),
        "height": 1,
        "allowed": ["G"],
        "travel": [(-0.3, 0), (0.3, 0)],
    }
    report = quality.mounting_clearance(
        b, [dict(spec, layer=k) for k in (1, 2)], masks={1: b.edge, 2: b.edge}
    )
    assert [v["net"] for v in report["failed"]] == ["S"]
    assert any(v["allowed"] and v["layer"] == 1 for v in report["evaluated"])
    assert any(
        v["layer"] == 2 and v["clearance_mm"] > 0.49 for v in report["evaluated"]
    )
    assert quality.mounting_clearance(b, [dict(spec, layer=1)])["unresolved"]
    with pytest.raises(ValueError):
        quality.mounting_clearance(b, [dict(spec, layer=1, height=-1)])
    p = replace(chassis, hole=Point(1, 0).buffer(0.03), plated=True)
    b.pads = [p, p]
    assert quality.mounting_clearance(b, [dict(spec, layer=1, hole="H.1")])[
        "unresolved"
    ]


def test_rotated_bottom_body_corner_and_scoped_overhang():
    from shapely import LineString

    shape = box(-0.5, 0, 0.5, 1)
    body = {
        "ref": "C1",
        "kind": "MLCC",
        "shape": shape,
        "layer": 2,
        "angle": 90,
        "axis": (0, 1),
        "center": (3.5, 3),
        "source": "drawing",
    }
    edges = {"score": [(0, 0), (0, 6)], "routed": [(0, 0), (6, 0)]}

    def run(parts, edges=edges, exceptions=()):
        return quality.body_clearance(parts, edges, minimum=2.5, exceptions=exceptions)

    r = run([body])
    assert not r["failed"]
    assert sorted(x["angle_deg"] for x in r["evaluated"]) == pytest.approx([0, 90])
    assert run([dict(body, shape=None)])["unresolved"]
    assert run([dict(body, axis=None)])["unresolved"]
    assert run([dict(body, fit="dnp")])["excluded"]
    assert run([dict(body, estimate=True)])["status"] == "incomplete"
    assert (
        len(run([body], {"corner": LineString([(0, 6), (0, 0), (6, 0)])})["evaluated"])
        == 2
    )
    assert run([body], {"arc": Point(3, 3).buffer(2).exterior})["failed"]
    edge_part = dict(body, kind="connector", ref="J1", center=(0.5, 0))
    checked = run(
        [edge_part],
        exceptions=[
            {"layer": 2, "ref": "J1", "edge": "score", "reason": "intentional"}
        ],
    )
    assert [x["edge"] for x in checked["failed"]] == ["routed"]
    assert checked["excluded"][0]["overhang"]


def test_mixed_plane_overrides_trace_and_zero_window():
    from dataclasses import replace

    top = pad("R", "1", "G", 2, 2, 1)
    both = replace(top, layers=(1, 2), plated=True, hole=Point(2, 2).buffer(0.1))
    b = CopperBoard(
        [both, pad("R", "2", "V", 7, 2)],
        [Trace("G", 1, 0.1, (2, 2), (4, 2), "wire")],
        [],
        [("G", 2, box(0, 0, 5, 5))],
        box(-1, -1, 9, 9),
    )
    defaults = [
        {"scope": "zone", "spokes": 4},
        {"scope": "layer", "layer": 2, "spokes": 3},
        {"scope": "pad", "layer": 2, "spokes": 0},
    ]
    spec = {"pad": "R.1", "layer": 2, "gap": 0.2, "defaults": defaults}
    r = quality.pad_connections(b, [spec, dict(spec, layer=1)], window=1)
    assert [t["attachment"] for t in r["evaluated"]] == ["isolated", "solid"]
    assert len(r["failed"]) == 1 and r["failed"][0]["tracks"] == [("wire", 0.1)]
    assert r["evaluated"][1]["expected"] == 0
    assert quality.pad_connections(
        b, [dict(spec, defaults=defaults + [{"scope": "pad", "spokes": 2}])], window=1
    )["unresolved"]
    pairs = [("R.1", "R.2", 1)]
    b.traces = []
    requests = [{"pad": f"R.{i}", "layer": 1, "gap": 0.2} for i in [1, 2]]
    assert quality.pad_connections(b, requests, window=1, pairs=pairs)["unresolved"]
    omitted = quality.pad_connections(
        b, [dict(i, fit="dnp") for i in requests], window=1, pairs=pairs
    )
    assert not omitted["unresolved"] and len(omitted["excluded"]) == 3


def test_thermal_native_control_units_and_layer_selection():
    from easyeda_powertoys.electrical import thermal_defaults

    model = {"connectMode": 1, "lineClearance": 0.25, "lineWidth": 0.2}
    rule = {
        "unit": "mm",
        "isSetDefault": True,
        "form": {"singleLayerPadModel": {"status": 1, "data": {"1": model}}},
    }
    table = {
        "net": [{"name": "G"}],
        "configuration": {"config": {"Plane": {"Copper Zone": {"copper": rule}}}},
    }
    pad = {"connectMode": "DIVERGENCE", "spokeSpace": 10, "spokeWidth": 8}
    defaults = thermal_defaults(table, "G", multi=False, pad=pad)
    zone, override = defaults
    assert zone["attachment"] == "solid" and zone["gap"] == 0.25
    assert override["attachment"] == "relieved"
    assert override["gap"] == pytest.approx(0.254)
    assert override["width"] == pytest.approx(0.2032)
    assert (
        thermal_defaults(table, "G", multi=False, pad={"connectMode": "DIRECT"})[-1][
            "attachment"
        ]
        == "solid"
    )
    with pytest.raises(ValueError):
        thermal_defaults(table, "G", multi=False, pad={"connectMode": "unexpected"})
    rule["unit"] = "inch"
    with pytest.raises(ValueError):
        thermal_defaults(table, "G", multi=False)
    rule["unit"] = "mil"
    rule["form"]["singleLayerPadModel"]["data"]["2"] = model
    with pytest.raises(ValueError):
        thermal_defaults(table, "G", multi=False)


def test_drawing_rotation_changes_axis_at_constant_body_gap():
    from shapely import LineString

    part = {
        "ref": "C2",
        "layer": 1,
        "kind": "MLCC",
        "axis": (1, 0),
        "source": "drawing",
        "shape": box(-1, -0.5, 1, 0.5),
    }
    for rotation, center in [(0, (0, 3)), (90, (0, 3.5))]:
        r = quality.body_clearance(
            [dict(part, angle=rotation, center=center)],
            {"score": [(-5, 0), (5, 0)]},
            minimum=2.5,
        )
        (row,) = r["evaluated"]
        assert row["angle_deg"] == pytest.approx(rotation)
        assert row["clearance_mm"] == pytest.approx(2.5)
    arc = LineString(Point(0, 0).buffer(5).exterior)
    r = quality.body_clearance([dict(part, axis=None)], {"arc": arc}, minimum=2.5)
    assert r["unresolved"] and all(x["angle_deg"] is None for x in r["evaluated"])


def test_mechanical_clearance_does_not_approve_unknown_shape_or_angular_data():
    b = fixture()
    b.edge = b.edge.difference(Point(3, 4).buffer(0.2))
    with pytest.raises(ValueError):
        quality.mounting_clearance(
            b,
            [
                {
                    "hole": "cutout:0",
                    "layer": 1,
                    "across_flats": 3,
                    "rotation": float("nan"),
                }
            ],
        )
    body = {
        "ref": "C2",
        "layer": 1,
        "shape": box(3, 3, 4, 4),
        "source": "drawing",
        "kind": "MLCC",
        "axis": (0, float("nan")),
    }
    with pytest.raises(ValueError):
        quality.body_clearance([body], {"tab": [(0, 0), (0, 10)]}, minimum=1)


def test_disconnected_inner_end_is_not_a_thermal_spoke():
    land = pad("R1", "1", "G", 2, 2, 1)
    ring = box(0, 0, 4, 4).difference(box(1.2, 1.2, 2.8, 2.8))
    pours = union_all([ring, box(1.95, 2, 2.05, 3), box(1.95, 1, 2.05, 1.48)])
    b = CopperBoard([land], [], [], [("G", 1, pours)], box(-1, -1, 5, 5))
    row = quality.pad_connections(
        b, [{"pad": "R1.1", "layer": 1, "gap": 0.3, "spokes": 2}], window=1
    )["evaluated"][0]
    assert row["status"] != "measured"
    assert row["spokes"] != 2


def test_supply_centerline_cannot_bridge_a_real_cutout():
    b = fixture()
    b.edge = b.edge.difference(box(1.4, 0.6, 1.6, 1.4))
    req = {
        "load": "U1.1",
        "supply": "C1.1",
        "ground": "C1.2",
        "net": "V",
        "reference": "G",
        "layer": 2,
    }
    r = quality.bypass_paths(b, [req], fitted={"U1", "C1"}, via_length=1.6)
    assert r["status"] == "incomplete"
    assert not r["evaluated"][0]["first"]
