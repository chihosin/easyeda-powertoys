"""Preflight the native PCB source when routing JSON cannot be exported."""

import json
import unittest

from easyeda_powertoys.layout import _native_outline
from easyeda_powertoys.layout_copper import (
    _matches_contours,
    _pour_contact,
    _shifted_tokens,
    source_routing,
)


def observed(data):
    return {"status": "read", "data": data}


def record(kind, identity):
    return json.dumps((kind, identity), separators=(",", ":"))


class NativeProfileTests(unittest.TestCase):
    def test_joins_small_native_roundoff_and_requires_the_whole_profile(self):
        board = {
            record("POLY", "a"): {"layerId": 11, "path": [0, 0, "L", 100, 0, 100, 90]},
            record("POLY", "b"): {"layerId": 11, "path": [100, 90, "ARC", 90, 90, 100]},
            record("POLY", "c"): {
                "layerId": 11,
                "path": [90.03, 100, "L", 0, 100, 0, 0],
            },
        }
        placement = {
            "boardOutline": {
                "path": [
                    [0.05, 0.05],
                    [2.49, 0.05],
                    [2.49, 2.286],
                    [2.286, 2.49],
                    [0.05, 2.49],
                    [0.05, 0.05],
                ]
            }
        }
        result = _native_outline(observed(board), observed(placement))
        self.assertEqual(result["status"], "read")
        self.assertGreater(len(result["data"]), 10)
        self.assertEqual(result["data"][0], result["data"][-1])
        board[record("POLY", "c")]["path"][0] = 90.06
        self.assertEqual(
            _native_outline(observed(board), observed(placement))["status"], "error"
        )

    def test_source_copper_must_match_native_filled_contours(self):
        path = [[0.1, 0.1, "L", 9.9, 0.1, 9.9, 9.9, 0.1, 9.9, 0.1, 0.1]]
        outline = observed([[0, 0], [2.54, 0], [2.54, 2.54], [0, 2.54], [0, 0]])
        source = {
            record("POUR", "gnd"): {"layerId": 1, "netName": "GND"},
            record("POURED", record("POURED", "gnd")): {
                "pourFill": [{"strokeWidth": 0, "fill": True, "path": path}]
            },
        }
        native = [
            {
                "pour": "gnd",
                "layer": 1,
                "fills": [{"fill": True, "width": 0, "source": path}],
            }
        ]
        self.assertEqual(
            source_routing(observed(source), observed(native), outline)["status"],
            "read",
        )
        native[0]["fills"][0]["width"] = 0.1
        self.assertEqual(
            source_routing(observed(source), observed(native), outline)["status"],
            "error",
        )


class PouredGeometryTests(unittest.TestCase):
    def test_repoured_contours_are_matched_one_to_one_without_order_dependence(self):
        stationary = [2, 2, "L", 3, 2, 3, 3, 2, 3, 2, 2]
        selected = [10, 20, "ARC", 180, 12, 20, "ARC", 180, 10, 20]
        translated, _ = _shifted_tokens(selected, 10, 12)
        noisy = stationary.copy()
        noisy[0] += 0.000005
        before = [stationary, selected]
        self.assertTrue(_matches_contours(before, [translated, noisy], {1: (10, 12)}))
        self.assertFalse(_matches_contours(before, [translated, noisy], {1: (10, 10)}))
        self.assertFalse(
            _matches_contours(before, [translated, translated], {1: (10, 12)})
        )
        noisy[0] += 0.0001
        self.assertFalse(_matches_contours(before, [translated, noisy], {1: (10, 12)}))
        translated[3] += 0.01
        self.assertFalse(
            _matches_contours(before, [translated, stationary], {1: (10, 12)})
        )

    def test_signal_clearance_is_measured_to_aperture_edge(self):
        outer = [(0, 0), (0, 100), (100, 100), (100, 0), (0, 0)]
        aperture = [(30, 30), (70, 30), (70, 70), (30, 70), (30, 30)]
        pad = [(40, 40), (60, 40), (60, 60), (40, 60), (40, 40)]
        rings = [(outer, (0, 0, 100, 100), -1), (aperture, (30, 30, 70, 70), 1)]
        self.assertEqual(_pour_contact(pad, rings, 6)[0], "clear")
        self.assertEqual(_pour_contact(pad, rings, 12), ("near", (), 10))


def test_arc_export_matches_the_placement_samples_in_order():
    from math import sqrt

    from easyeda_powertoys.layout import _routing_arcs_match

    r = [[0, 0], [1, 0], [2, 1, 90], [2, 2], [0, 2], [0, 0]]
    p = [[0, 0], [1, 0], [1 + sqrt(0.5), 1 - sqrt(0.5)], [2, 1], [2, 2], [0, 2], [0, 0]]
    assert _routing_arcs_match(r, p)
    assert not _routing_arcs_match(r, p[:2] + p[3:])
    assert not _routing_arcs_match(r, p[:-1])
    assert not _routing_arcs_match(r[:2] + [[2, 1, -90]] + r[3:], p)
    assert not _routing_arcs_match(r, p[:2] + [[1.8, 0.25]] + p[3:])
    assert not _routing_arcs_match([*r, r[0]], p)
