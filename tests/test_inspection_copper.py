"""Physical failures shared by audit, inspection and production."""

import pytest

pytest.importorskip("shapely")
from easyeda_powertoys.copper import CopperBoard, Trace, Via
from easyeda_powertoys.design import Pad
from shapely import Point, Polygon, box


def land(ref, x):
    g = Point(x, 0).buffer(0.15)
    return Pad(ref, "1", "S", (1,), (x, 0), g, g, Polygon(), False)


@pytest.mark.parametrize("length", [0, 1.27])
def test_physical_end_preserves_ids(length):
    tracks = [
        Trace("S", 1, 0.15, (0, 0), (5.08, 0), "trunk"),
        Trace("S", 1, 0.15, (2.54, 0), (2.54, 2.54), "leg"),
        Trace("S", 1, 0.18, (2.54, 2.54), (2.54, length), "copy"),
    ]
    board = CopperBoard(
        [land("A", 0), land("B", 5.08)], tracks, [], [], box(-1, -1, 7, 5)
    )
    for lines in [tracks, list(reversed(tracks))]:
        board.traces = lines
        assert [row[-1] for row in board.audit()["open_ends"]] == [(2.54, 2.54)]
        (finding,) = board.audit_findings()
        assert set(finding.objects) == {"leg", "copy"}
    board.traces = tracks + [Trace("S", 1, 0.15, (2.54, 2.54), (2.54, 4), "exit")]
    assert [row[-1] for row in board.audit()["open_ends"]] == [(2.54, 4)]


def test_copper_policy_and_new_evidence():
    from easyeda_powertoys.copper import copper_issues

    b = CopperBoard(
        [land("J1", 4)],
        [Trace("G", 1, 0.05, (1.95, 2), (2.05, 2), "buried")],
        [Via("G", (2, 2), 0.6, 0.3, "via")],
        [],
        box(-1, -1, 6, 4),
    )
    report = b.audit()
    assert copper_issues(report) == (["inside_drill"], [])
    report["inside_drill"] = []
    assert copper_issues(report) == ([], [])
    for key in (
        "open_ends",
        "disconnected",
        "isolated_fills",
        "shorts",
        "inside_drill",
        "point_contacts",
    ):
        assert copper_issues(dict(report, **{key: False})) == ([], [key])
        assert copper_issues(
            dict(report, **{key: {"N": []} if key == "disconnected" else ["bad"]})
        ) == ([key], [])


def test_touching_corners_do_not_become_clear_through_another_path():
    from easyeda_powertoys.copper import copper_issues
    from easyeda_powertoys.inspection import measure, parse

    board = CopperBoard(
        [],
        [],
        [],
        [
            ("S", 1, box(0, 0, 1, 1)),
            ("S", 1, box(1, 1, 2, 2)),
            ("S", 1, box(0.4, 0.7, 1.6, 1.3)),
        ],
        box(-1, -1, 3, 3),
    )
    measured = measure(board, parse(["project", "check", "films"]))
    assert "point_contacts" in copper_issues(measured["copper"])[0]
    assert not measured["copper"]["disconnected"]
    assert "copper.point_contacts" in measured["failed"]
    assert "copper.minimum" in measured["missing"]


def test_exact_copy_preserves_union_but_a_missing_bridge_splits_pads():
    from easyeda_powertoys import quality
    from easyeda_powertoys.measurements import metal
    from easyeda_powertoys.stackup import Stackup

    stack = Stackup(
        (1, 15, 16, 2),
        ("TOP", "SIGNAL", "SIGNAL", "BOTTOM"),
        (0.035,) * 4,
        (0.4, 0.6, 0.4),
        "test",
    )
    trunk = Trace("S", 1, 0.15, (0, 0), (5.08, 0), "trunk")
    copy = Trace("S", 1, 0.15, trunk.b, trunk.a, "copy")
    leg = Trace("S", 1, 0.15, (2.54, 0), (2.54, 2.54), "sense")
    inner = Trace("S", 15, 0.15, trunk.a, trunk.b, "inner")
    board = CopperBoard(
        [land("A", 0), land("B", 5.08)],
        [trunk, copy, leg, inner],
        [],
        [],
        box(-1, -1, 7, 5),
        stack,
    )
    both = metal(board, "S", 1)
    inventory = quality.route_inventory(board)
    assert len(inventory["overlaps"]) == 2
    assert all(
        set(row["objects"]) == {"copy", "trunk"} for row in inventory["overlaps"]
    )
    board.traces = [trunk, leg]
    assert both.equals(metal(board, "S", 1))
    assert not board.audit()["disconnected"]
    assert not quality.route_inventory(board)["overlaps"]
    board.traces = [leg]
    assert board.audit()["disconnected"]
