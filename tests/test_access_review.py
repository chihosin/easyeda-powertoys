"""Fixture access, assembly states, placement orientation and return continuity."""

import pytest

pytest.importorskip("shapely")
from easyeda_powertoys import delivery, inspection, quality
from easyeda_powertoys.copper import CopperBoard, Via
from easyeda_powertoys.design import Pad
from shapely import LineString, Point, Polygon, box


def pad(ref, net, x, y):
    shape = Point(x, y).buffer(0.5)
    return Pad(ref, "1", net, (1,), (x, y), shape, shape, Polygon(), False)


def probe_board():
    return CopperBoard(
        [pad("U1", "S", 1, 1), pad("J1", "G", 3, 1), pad("J2", "G", 1, 2)],
        [],
        [],
        [],
        box(0, 0, 6, 6),
    )


def test_reachable_contact_and_shank():
    b = probe_board()
    target = {
        "net": "S",
        "purpose": "reset",
        "terminal": "U1.1",
        "return_terminal": "J1.1",
        "ground": "G",
        "layers": [1],
        "reading": "3 V at idle",
        "maximum": 3,
    }

    def run(obstacles=(), mask=None):
        return inspection.probe_access(
            b,
            [target],
            masks={1: mask if mask is not None else b.edge},
            tip=0.2,
            shank=0.8,
            tolerance=0.05,
            obstacles=obstacles,
            enclosure=True,
        )

    (row,) = run()["evaluated"]
    assert row["status"] == "measured"
    assert {p["ground"] for p in row["pairs"]} == {"J1.1"}
    assert run([{"layer": 1, "ref": "D1", "shape": box(0, 0, 1.2, 3), "height": 2}])[
        "failed"
    ]
    assert run(mask=box(2, 0, 6, 6))["failed"]
    # The nearest points and the centers collide, but two off-center probes fit.
    target["maximum"] = 2.45
    reach = inspection.probe_access(
        b, [target], masks={1: b.edge}, tip=0.2, shank=2.2, tolerance=0, enclosure=True
    )
    assert reach["status"] == "measured"
    assert 2.2 <= reach["evaluated"][0]["pairs"][0]["distance_mm"] <= 2.45
    target["reading"] = None
    assert run()["unresolved"]


def test_programming_links_are_mode_specific():
    from dataclasses import replace

    b = probe_board()
    b.pads.extend([pad("R1", "S", 1.8, 1), replace(pad("R1", "G", 3.8, 1), pin="2")])
    req = [
        {
            "device": "U1",
            "mode": mode,
            "roles": {"boot": {"pin": "U1.1", "access": [{"pad": pad, "clear": True}]}},
            "firmware": True,
            "state": True,
        }
        for mode, pad in (("recovery", "J1.1"), ("update", "U1.1"))
    ]

    def report(fitted):
        return inspection.programming_paths(
            b,
            req,
            fitted=fitted,
            links=[{"ref": "R1", "a": "R1.1", "b": "R1.2"}],
            variant="test",
        )

    assert report({"R1", "U1", "J1"})["status"] == "measured"
    assert [r["mode"] for r in report({"U1", "J1"})["failed"]] == ["recovery"]
    req[1]["firmware"] = None
    assert report({"U1", "J1"})["unresolved"]


def test_orientation_uses_real_marks_and_offset():
    dot = Point(1, 0).buffer(0.08)
    spec = {
        "ref": "D1",
        "part": "red",
        "package": "0603",
        "role": "cathode",
        "pin": "1",
        "revision": "A",
        "layer": 1,
        "center": (0, 0),
        "angle": 0,
        "region": box(0.8, -0.3, 1.2, 0.3),
        "body": box(-0.5, -0.3, 0.5, 0.3),
        "offset": 90,
        "template": dot,
        "minimum_iou": 0.9,
    }
    pose = {"center": (0, 0), "angle": 360, "layer": 1, "pin": "1"}

    def check(mark, rotation=90):
        return delivery.orientation_review(
            [spec],
            legend={1: mark},
            masks={1: box(-0.5, -0.1, 0.5, 0.1)},
            placements={"D1": pose},
            cpl={"D1": dict(pose, angle=rotation)},
            tolerance=0.01,
            angle_tolerance=0.01,
        )["evaluated"][0]

    assert check(dot)["status"] == "measured"
    assert check(Polygon())["mark"] == "missing"
    assert check(dot, 270)["status"] == "failed"
    assert check(Point(-1, 0).buffer(0.08))["mark"] == "missing"
    spec["body"] = box(-2, -2, 2, 2)
    assert check(dot)["mark"] == "hidden"


def test_stitching_seam_and_exclusion():
    line = LineString([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)])
    b = CopperBoard(
        [],
        [],
        [
            Via("G", p, 0.4, 0.2, str(i))
            for i, p in enumerate(((2, 0), (10, 0), (6, 10)))
        ],
        [("G", layer, box(-1, -1, 11, 11)) for layer in (1, 2)],
        box(-1, -1, 11, 11),
    )
    boundary = {"line": line, "net": "G", "layers": [1, 2], "band": 0.5}

    def measured():
        return quality.emc_review(b, perimeters=[boundary])["evaluated"][0]

    assert measured()["intervals_mm"] == [8, 14, 18]
    boundary["line"] = LineString([(10, 10), (0, 10), (0, 0), (10, 0), (10, 10)])
    assert sorted(measured()["intervals_mm"]) == [8, 14, 18]
    boundary["line"] = line
    boundary["exclude"] = [(38, 1)]
    assert sum(measured()["intervals_mm"]) == 37
    b.zones = b.zones[:1]
    assert measured()["intervals_mm"] == [37]


def test_transition_does_not_cross_an_isolated_region():
    plane = box(0, 0, 4, 4).difference(Point(2, 2).buffer(0.4))
    b = CopperBoard(
        [],
        [],
        [Via("S", (2, 2), 0.4, 0.2, "signal"), Via("G", (3, 2), 0.4, 0.2, "stitch")],
        [("G", 1, plane), ("G", 2, plane)],
        box(0, 0, 5, 5),
        pour_ids=("A", "B"),
    )
    spec = {
        "via": "signal",
        "layers": [1, 2],
        "references": ["G", "G"],
        "regions": {1: "A", 2: "B"},
        "maximum": 1,
    }

    def review():
        return quality.emc_review(b, transitions=[spec])["evaluated"][0]

    assert review()["nearest"] == (1, "stitch")
    b.zones[1] = ("G", 2, plane.difference(box(2.49, 0, 2.51, 4)))
    assert review()["status"] == "unresolved"
    spec["anchors"] = {1: (1, 1), 2: (1, 1)}
    assert review()["nearest"] is None
    assert review()["rejected"][0]["id"] == "stitch"


def test_wrong_and_ambiguous_marks_on_bottom():
    mark = Point(0, 1).buffer(0.05)
    spec = {
        "ref": "D1",
        "part": "red",
        "package": "0603",
        "role": "cathode",
        "pin": "1",
        "revision": "A",
        "layer": 2,
        "center": (0, 0),
        "angle": 0,
        "region": box(-0.4, 0.8, 0.4, 1.2),
        "wrong_regions": [box(-0.4, -1.2, 0.4, -0.8)],
        "template": mark,
        "body": box(-0.5, -0.3, 0.5, 0.3),
        "offset": 0,
        "minimum_iou": 0.9,
    }
    poses = {"D1": {"center": (0, 0), "angle": 0, "layer": 2, "pin": "1"}}

    def result(ink):
        return delivery.orientation_review(
            [spec],
            legend={2: ink},
            masks={2: box(-0.5, -0.1, 0.5, 0.1)},
            placements=poses,
            cpl=poses,
            tolerance=0.01,
            angle_tolerance=0.01,
        )["evaluated"][0]

    reflected = Point(0, -1).buffer(0.05)
    assert result(reflected)["mark"] == "visible"
    assert result(mark)["mark"] == "wrong"
    assert result(mark.union(reflected))["mark"] == "ambiguous"


def test_probe_face_shank_qualified_via_and_population():
    from dataclasses import replace

    from easyeda_powertoys.copper import Trace

    b = probe_board()
    b.vias = [Via("S", (1, 3), 0.8, 0.2, "test")]
    b.traces = [Trace("S", 1, 0.1, (1, 1), (1, 3), "stub")]
    target = {
        "net": "S",
        "purpose": "reset",
        "terminal": "U1.1",
        "return_terminal": "J1.1",
        "ground": "G",
        "layers": [1],
        "reading": "3V",
        "maximum": 4,
    }
    opening = box(0.5, 2.5, 1.5, 3.5)
    ground = box(2.5, 0.5, 3.5, 1.5)

    def check(mask, tip=0.15, objects=()):
        return inspection.probe_access(
            b,
            [target],
            masks={1: mask, 2: b.edge},
            tip=tip,
            shank=0.8,
            tolerance=0.01,
            obstacles=objects,
            enclosure=True,
        )

    assert check(ground)["failed"]
    assert check(opening.union(ground), 0.31)["failed"]
    (row,) = check(opening.union(ground))["evaluated"]
    assert row["pairs"][0]["signal"] == "test"
    obstacle = {"layer": 1, "ref": "R8", "height": 2, "shape": box(1.35, 2, 2, 4)}
    assert (
        check(opening.union(ground), objects=[dict(obstacle, fit="dnp")])["status"]
        == "measured"
    )
    blocked = check(
        opening.union(ground), objects=[dict(obstacle, shape=box(0.2, 2, 1.8, 4))]
    )
    assert blocked["failed"][0]["obstacles"] == ["R8"]
    b.pads[1] = replace(b.pads[1], layers=(2,))
    assert check(b.edge)["failed"]
    target["layers"] = [2]
    assert check(b.edge)["status"] == "measured"
    target["layers"] = [1]
    assert check(ground.union(b.pads[2].copper).union(opening))["failed"]


def test_programming_occurrence_and_missing_boot_evidence():
    from types import SimpleNamespace as Record

    b = probe_board()
    c = Record(
        terminal=Record(sheet_path="/a/", designator="U1", pin="1"),
        pcb_net_name="S",
        pads=[Record(local_id=None)],
    )
    target = {
        "device": "U1",
        "mode": "recovery",
        "instance": "/a/",
        "firmware": True,
        "state": True,
        "roles": {
            "reset": {
                "pin": "U1.1",
                "net": "S",
                "access": [{"pad": "U1.1", "clear": True}],
            }
        },
    }

    def run(req, links=()):
        return inspection.programming_paths(
            b,
            [req],
            fitted={"U1", "C1", "C2"},
            links=links,
            variant="test",
            connections=[c],
            options=[
                {
                    "values": {"C1": 10, "C2": 10},
                    "maximum": 15,
                    "units": "uF",
                    "parallel": True,
                    "purpose": "supply",
                    "source": "spec",
                }
            ],
        )

    r = run(target)
    assert [row["check"] for row in r["failed"]] == ["population"]
    assert r["failed"][0]["total"] == 20
    assert run(dict(target, instance="/b/"))["unresolved"]
    assert run(dict(target, firmware=None))["unresolved"]
    wrong = dict(target, roles={"reset": {"pin": "U1.1", "net": "G", "access": []}})
    assert any(row["check"] == "programming" for row in run(wrong)["failed"])
    assert run(target, [{"ref": "C2", "a": "missing", "b": "U1.1"}])["unresolved"]


def test_drawing_identity_and_dnp():
    dot = Point(1, 0).buffer(0.1)
    part = {
        "ref": "C1",
        "part": "P",
        "revision": "R1",
        "package": "CAP",
        "pin": "1",
        "role": "positive",
        "angle": 0,
        "center": (0, 0),
        "layer": 1,
        "body": box(-0.2, -0.2, 0.2, 0.2),
        "template": dot,
        "region": dot.buffer(0.1),
        "minimum_iou": 0.9,
        "offset": 90,
    }
    pose = {"angle": 0, "layer": 1, "center": (0, 0), "pin": "1"}

    def run(spec, cpl):
        return delivery.orientation_review(
            [spec],
            placements={"C1": pose},
            cpl={"C1": cpl},
            legend={1: dot},
            masks={1: part["body"]},
            tolerance=0.01,
            angle_tolerance=0.01,
        )

    assert run(part, dict(pose, angle=90, revision="R2"))["failed"]
    assert run(part, dict(pose, angle=90, pin="2"))["failed"]
    for field in ("angle", "layer", "center"):
        assert run(part, {k: v for k, v in pose.items() if k != field})["unresolved"]
    assert run(part, {})["unresolved"]
    assert run(dict(part, fit="dnp"), {})["excluded"]


def test_emc_signal_via_coverage_exclusions_and_filter():
    from easyeda_powertoys.copper import Trace

    b = probe_board()
    b.vias = [Via("S", (2, 3), 0.4, 0.2, "signal")]
    b.traces = [
        Trace("S", 1, 0.15, (1, 1), (2, 3), "first"),
        Trace("S", 2, 0.15, (2, 3), (5, 3), "second"),
    ]
    b.zones = [("G", 1, box(2.7, 0.5, 5, 4)), ("G", 2, box(2.7, 0.5, 5, 4))]
    report = quality.emc_review(b, signals=[{"net": "S", "reference": "G"}])
    assert any(x.get("objects") == ["signal"] for x in report["unresolved"])
    from easyeda_powertoys.geometry import reference_details

    independent = reference_details(b, b.traces, "G")
    by_layer = {v["layer"]: v for v in report["evaluated"] if v["check"] == "coverage"}
    assert set(by_layer) == {1, 2}
    for layer, row in by_layer.items():
        for key in ("gaps", "missing_area", "reference_ids", "missing_length"):
            assert row[key] == independent[layer][key]
    transition = {"via": "signal", "layers": [1, 2], "references": ["G", "V"]}
    assert quality.emc_review(b, transitions=[transition])["unresolved"]
    cable = {
        "pin": "U1.1",
        "load": "J1.1",
        "filters": [{"ref": "D1", "input": "U1.1", "output": "J1.1"}],
        "ground": "J1.1",
        "configuration": "fixture",
    }
    cable["return"] = "J1.1"
    r = quality.emc_review(
        b,
        cables=[cable],
        loops=[{"state": "on", "points": [(0, 0), (2, 0), (2, 3), (0, 3), (0, 0)]}],
    )
    assert r["advisory"][0]["omitted"] == ["D1"]
    assert next(t for t in r["evaluated"] if t["check"] == "loop")["area_mm2"] == 6
    cable["load"] = "missing"
    assert quality.emc_review(b, cables=[cable])["unresolved"]


def test_closed_connector_cannot_cover_initial_load_and_reset():
    from dataclasses import replace

    board = probe_board()
    board.pads.append(replace(pad("U1", "G", 3, 1), pin="2"))
    paths = [
        {
            "device": "U1",
            "state": True,
            "firmware": True,
            "mode": mode,
            "roles": {
                "data": {
                    "pin": "U1.1",
                    "net": "S",
                    "access": [{"pad": "U1.1", "clear": opened}],
                },
                "ground": {
                    "pin": "U1.2",
                    "net": "G",
                    "access": [{"pad": "J1.1", "clear": True}],
                },
            },
        }
        for mode, opened in (("initial", False), ("update", True), ("reset", False))
    ]

    def result():
        return inspection.programming_paths(
            board, paths, links=[], variant="assembled", fitted={"U1", "J1"}
        )

    assert sorted((r["mode"], r["role"]) for r in result()["failed"]) == [
        ("initial", "data"),
        ("reset", "data"),
    ]
    paths[1]["roles"]["data"]["pin"] = "U1.2"
    assert len(result()["failed"]) == 3
    board.pads = [p for p in board.pads if p.ref != "J1"]
    assert {r["mode"] for r in result()["unresolved"]} == {"initial", "update", "reset"}


def test_shared_opening_needs_the_return_on_the_correct_face_and_component():
    from dataclasses import replace

    b = probe_board()
    t = {
        "terminal": "U1.1",
        "return_terminal": "J1.1",
        "net": "S",
        "ground": "G",
        "purpose": "reset",
        "reading": "idle",
        "maximum": 4,
        "layers": [1],
    }

    def check():
        return inspection.probe_access(
            b,
            [t],
            masks={1: b.edge, 2: b.edge},
            tip=0.2,
            shank=0.3,
            tolerance=0.02,
            enclosure=True,
        )

    assert check()["status"] == "measured"
    b.pads[1] = replace(b.pads[1], layers=(2,))
    assert not check()["evaluated"][0]["pairs"]


def test_disconnected_component_cannot_authorize_a_programming_bridge():
    b = probe_board()
    b.pads.extend([pad("R1", "A", 4, 2), pad("R1", "B", 4, 4)])
    req = {
        "device": "U1",
        "mode": "update",
        "firmware": True,
        "state": True,
        "roles": {"data": {"pin": "U1.1", "access": [{"pad": "J1.1", "clear": True}]}},
    }
    result = inspection.programming_paths(
        b,
        [req],
        fitted={"U1", "J1", "R1"},
        variant="test",
        links=[{"ref": "R1", "a": "U1.1", "b": "J1.1"}],
    )
    assert result["status"] != "measured"
    assert not result["evaluated"][0]["paths"]


def test_probe_result_cannot_be_reused_after_moving_the_signal_pad():
    b = probe_board()
    target = {
        "net": "S",
        "purpose": "reset",
        "terminal": "U1.1",
        "return_terminal": "J1.1",
        "ground": "G",
        "layers": [1],
        "maximum": 3,
        "reading": "idle",
    }
    probes = inspection.probe_access(
        b,
        [target],
        masks={1: b.edge},
        tip=0.2,
        shank=0.3,
        tolerance=0.01,
        enclosure=True,
    )
    req = {
        "device": "U1",
        "mode": "initial",
        "firmware": True,
        "state": True,
        "roles": {
            "reset": {"pin": "U1.1", "access": [{"pad": "U1.1", "probe": "reset"}]}
        },
    }

    def check():
        return inspection.programming_paths(
            b, [req], fitted={"U1", "J1"}, variant="test", links=[], probes=probes
        )

    assert check()["status"] == "measured"
    probes["variant"] = "other"
    assert check()["status"] == "incomplete"
    probes["variant"] = "test"
    b.pads[0] = pad("U1", "S", 5, 5)
    assert check()["status"] == "incomplete"


def test_cable_cannot_use_an_unfitted_connector():
    b = probe_board()
    spec = {
        "pin": "U1.1",
        "load": "U1.1",
        "return": "J1.1",
        "ground": "J1.1",
        "filters": [],
        "configuration": "harness",
    }
    result = quality.emc_review(b, cables=[spec], fitted={"J1"})
    assert result["status"] == "incomplete"
    assert result["evaluated"][0]["missing_endpoints"] == ["U1"]
    assert (
        quality.emc_review(b, cables=[spec], fitted={"U1", "J1"})["status"]
        == "measured"
    )
    spec["filters"] = [{"ref": "D1", "input": "U1.1", "output": "J1.1"}]
    assert (
        quality.emc_review(b, cables=[spec], fitted={"U1", "J1", "D1"})["status"]
        == "incomplete"
    )


def test_missing_incident_signal_traces_cannot_be_stitched_by_a_remote_plane():
    b = probe_board()
    b.vias = [Via("S", (1, 1), 0.4, 0.2, "s"), Via("G", (3, 3), 0.4, 0.2, "g")]
    b.zones = [("G", layer, box(2, 2, 4, 4)) for layer in (1, 2)]
    b.pour_ids = ("A", "B")
    req = {
        "via": "s",
        "layers": [1, 2],
        "regions": {1: "A", 2: "B"},
        "references": ["G", "G"],
        "maximum": 5,
    }
    r = quality.emc_review(b, transitions=[req])
    assert r["status"] == "incomplete"


def test_transition_must_match_the_selected_signal_reference():
    from easyeda_powertoys.copper import Trace

    plane = box(0, 0, 5, 5).difference(Point(2, 2).buffer(0.4))
    b = CopperBoard(
        [],
        [Trace("S", k, 0.15, (2, 2), (1, 2), f"run{k}") for k in (1, 2)],
        [Via("S", (2, 2), 0.4, 0.2, "signal"), Via("G", (3, 2), 0.4, 0.2, "stitch")],
        [("G", 1, plane), ("G", 2, plane)],
        box(0, 0, 5, 5),
        pour_ids=("A", "B"),
    )
    transition = {
        "via": "signal",
        "layers": [1, 2],
        "references": ["G", "G"],
        "regions": {1: "A", 2: "B"},
        "maximum": 2,
    }

    def status(net):
        r = quality.emc_review(
            b, signals=[{"net": "S", "reference": net}], transitions=[transition]
        )
        return next(x["status"] for x in r["evaluated"] if x["check"] == "transition")

    assert status("G") == "measured"
    assert status("V") == "unresolved"
    assert quality.emc_review(b, transitions=[transition])["status"] == "measured"
    b.zones = [("G", k, box(2.5, 1, 4, 4)) for k in (1, 2)]
    assert status("G") == "unresolved"
    assert quality.emc_review(b, transitions=[transition])["status"] == "incomplete"
