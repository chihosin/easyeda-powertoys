"""Cross-check native profile edges and exercise the SVG paths used by the desktop."""

import json
from collections import Counter

import pytest
from easyeda_powertoys.layout import _outline


def read(data):
    return {"status": "read", "data": data}


def record(kind, number):
    return json.dumps([kind, str(number)])


def test_segmented_profile_matches_reordered_and_reversed_native_edges():
    mm_path = [[0, 0], [2.54, 0], [2.54, 5.08], [0, 5.08], [0, 0]]
    route = read({"boardOutline": {"path": mm_path}})
    records = {
        record("LINE", 0): {
            "layerId": 11,
            "startX": 100,
            "startY": 0,
            "endX": 0,
            "endY": 0,
        },
        record("POLY", 1): {"layerId": 11, "path": [0, 200, "L", 100, 200, 100, 0]},
        record("LINE", 2): {
            "layerId": 11,
            "startX": 0,
            "startY": 0,
            "endX": 0,
            "endY": 200,
        },
    }
    assert _outline(route, read(records)) == read(mm_path)
    records[record("LINE", 2)]["endY"] = 199
    assert _outline(route, read(records))["status"] == "error"


def test_matching_edge_count_does_not_hide_missing_or_interior_edges():
    route = read(
        {
            "boardOutline": {
                "path": [[0, 0], [2.54, 0], [2.54, -2.54], [0, -2.54], [0, 0]]
            }
        }
    )
    rect = record("POLY", 0)
    assert (
        _outline(
            route, read({rect: {"layerId": 11, "path": ["R", 0, 0, 100, 100, 0, 0]}})
        )["status"]
        == "read"
    )
    for path in (
        ["R", 10, 0, 100, 100, 0, 0],
        [0, 0, "L", 100, 0, 0, -100, 100, -100, 0, 0],
    ):
        assert (
            _outline(route, read({rect: {"layerId": 11, "path": path}}))["status"]
            == "error"
        )
    rotated = {"layerId": 11, "path": ["R", 100, -100, 100, 100, 180, 0]}
    assert _outline(route, read({rect: rotated}))["status"] == "read"


def test_native_strokes_keep_arcs_and_report_an_unknown_tail():
    from easyeda_powertoys.layout_render import _strokes

    paths = {
        "polyline": [1, 2, "L", 3, 4, 4, 5],
        "crc": ["CIRCLE", 0, 0, 10],
        "rectangle": ["R", 10, 0, 20, 30, 0, 0],
        "arc": [10, 20, "ARC", -180, 10, 30],
        "unsupported": [1, 2, "L", 3, 4, "CARC", 90, 5, 6],
    }
    records = {
        record("POLY", key): {"layerId": 3, "width": 2, "path": path}
        for key, path in paths.items()
    }
    gaps = Counter()
    strokes = _strokes({"sections": {"source_records": read(records)}}, 3, gaps)
    assert Counter({s.source: len(s.paths[0]) - 1 for s in strokes}) == {
        "polyline": 2,
        "crc": 4,
        "rectangle": 4,
        "arc": 1,
    }
    assert gaps == {"unrendered_layer_3_poly": 1}
    start, end = next(s.paths[0] for s in strokes if s.source == "arc")
    assert end.angle == -180
    assert end.arc(start)[:2] == pytest.approx((0.254, -0.635))
