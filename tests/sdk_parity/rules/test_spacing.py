import pytest
from easyeda_powertoys import route_checks
from easyeda_powertoys.copper import CopperBoard, Trace
from easyeda_powertoys.stackup import Stackup
from shapely import box


def board(*traces):
    stack = Stackup(
        (1, 16, 2), ("TOP", "SIGNAL", "BOTTOM"), (0.035,) * 3, (0.5, 0.5), "test"
    )
    return CopperBoard([], list(traces), [], [], box(-2, -2, 8, 8), stack)


def test_all_conflicts_locate_injected_bridge_and_distinct_near_miss():
    a = Trace("A", 16, 0.2, (0, 0), (4, 0), "aa")
    b = Trace("B", 16, 0.2, (0, 0.375), (4, 0.375), "bb")
    bridge = Trace("A", 16, 0.2, (2, 0), (2, 1), "bridge")
    back = Trace("B", 2, 0.2, (0, 0), (4, 0), "back")
    safe = route_checks.check_spacing(board(a, b, back), 0.175)
    assert safe["status"] == "checked" and safe["conflicts"] == []
    assert safe["minimum"]["mm"] == pytest.approx(0.175)
    result = route_checks.check_spacing(
        board(a, b, bridge, back), 0.2, net="A", peer="B"
    )
    assert result["rule"] == {"source": "caller", "minimum_mm": 0.2}
    assert result["scope"]["layers"] == [1, 16, 2]
    assert result["status"] == "conflicts"
    assert len(result["conflicts"]) == 2
    short, gap = sorted(result["conflicts"], key=lambda r: r["mm"])
    assert (
        short["layer"] == 16
        and short["type"] == "bridge"
        and set(short["objects"]) == {"bb", "bridge"}
    )
    assert short["overlap_mm2"] == pytest.approx(0.04)
    assert short["points"][0] == pytest.approx((2, 0.375))
    assert gap["type"] == "spacing" and gap["mm"] == pytest.approx(0.175)
    assert gap["points"][0][1] == pytest.approx(0.1)
    assert gap["points"][1][1] == pytest.approx(0.275)
    assert gap["kinds"] == ["track", "track"] and gap["nets"] == ["A", "B"]


def test_no_peer_is_not_a_clearance_pass():
    a = Trace("A", 1, 0.2, (0, 0), (4, 0), "aa")
    b = Trace("B", 2, 0.2, (0, 0), (4, 0), "bb")
    result = route_checks.check_spacing(board(a, b), 0.2, net="A", peer="B")
    assert (
        result["status"] == "unresolved"
        and result["minimum"] is None
        and result["unresolved"]
    )


@pytest.mark.parametrize("threshold", [float("nan"), float("inf"), -1, True])
def test_invalid_threshold(threshold):
    with pytest.raises(ValueError):
        route_checks.check_spacing(board(), threshold)


def test_contact_at_zero_limit_and_scoped_minimum_above_search_threshold():
    a = Trace("A", 1, 0.25, (0, 0), (4, 0), "aa")
    b = Trace("B", 1, 0.25, (0, 0.25), (4, 0.25), "bb")
    c = Trace("C", 1, 0.25, (0, 3), (4, 3), "cc")
    result = route_checks.check_spacing(board(a, b, c), 0)
    (item,) = result["conflicts"]
    assert item["type"] == "contact" and item["mm"] == item["overlap_mm2"] == 0
    far = route_checks.check_spacing(board(a, b, c), 0.1, net="C")
    assert far["minimum"]["nets"] == ["C", "B"]
    assert far["minimum"]["mm"] == pytest.approx(2.5)


@pytest.mark.parametrize(("net", "peer"), [("A", "A"), (None, "B"), ("", None)])
def test_bad_scope_rejected(net, peer):
    with pytest.raises(ValueError):
        route_checks.check_spacing(board(), 0.1, net=net, peer=peer)


def test_missing_fill_cannot_be_reported_as_conflict_free():
    b = board(
        Trace("A", 1, 0.2, (0, 0), (4, 0), "aa"),
        Trace("B", 1, 0.2, (0, 1), (4, 1), "bb"),
    )
    b.pour_ids = ("expected",)
    with pytest.raises(ValueError, match="fill"):
        route_checks.check_spacing(b, 0.2)
