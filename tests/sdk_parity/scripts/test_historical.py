"""Offline regression observations with synthetic terminals and copper."""

import runpy
from copy import deepcopy
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[3] / "tools/sdk_parity/historical.py"


def test_page_diagnostic_multiset_retains_repeated_ids_and_terminals():
    compare = runpy.run_path(str(TOOL))["compare_erc"]
    primitive = {"sheet": "page", "primitiveId": "local", "name": "U1(a)"}
    record = {"rule": "ATTR", "type": "warn", "primitives": [primitive]}
    receipt = {"page": {"erc": [record, record]}}
    names = {("page", "local"): "U1"}
    terminals = {"U1": [("1", "P"), ("2", "N")]}
    expected = compare(receipt, names, terminals)
    assert len(expected) == 2
    assert expected[0][-1][0][-1] == (("1", "P"), ("2", "N"))
    swapped = {"U1": [("2", "P"), ("1", "N")]}
    with pytest.raises(ValueError):
        compare(receipt, names, swapped, expected)
    changed = deepcopy(receipt)
    changed["page"]["erc"][1] = dict(record, rule="NET")
    with pytest.raises(ValueError):
        compare(changed, names, terminals, expected)
    with pytest.raises(ValueError):
        compare(receipt, {("page", "local"): "U2"}, terminals, expected)


def test_routing_reports_reference_gaps_clearance_and_pair_skew():
    pytest.importorskip("shapely")
    from easyeda_powertoys.copper import Trace, Via
    from shapely import box

    inspect = runpy.run_path(str(TOOL))["route_metrics"]
    routes = [
        Trace("DP", 1, 0.3, (0, 0), (3, 0)),
        Trace("DM", 1, 0.3, (0, 1), (2, 1)),
        Trace("RF", 1, 0.2, (0, 2), (4, 2)),
    ]
    guard = box(3.5, -1, 6, 4)
    plane = box(-1, -1, 5, 4)
    via = Via("DM", (3.6, 3), 0.4, 0.2)
    args = routes, [via], guard, ("DP", "DM"), {"RF"}
    healthy = inspect(*args, ground=plane)
    assert healthy["skew_mm"] == 1
    assert healthy["skew_with_vias_mm"] == 0
    assert healthy["return_gap_mm2"]["RF"] == 0
    assert healthy["guard_vias"] == [(3.6, 3)]
    assert healthy["guard_tracks"] == [("RF", 1, (0, 2), (4, 2))]
    broken = inspect(*args, ground=plane - box(1, 1.5, 2, 3))
    assert broken["return_gap_mm2"]["RF"] == pytest.approx(0.2)
    with pytest.raises(ValueError):
        inspect(*args, ground=plane - plane)
    with pytest.raises(ValueError):
        inspect(routes[1:], *args[1:], ground=plane)
