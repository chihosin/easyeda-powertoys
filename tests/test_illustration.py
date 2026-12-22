import math

import pytest
from easyeda_powertoys.fab.illustration import (
    Style,
    _clip,
    contour,
    palette,
    validate_faces,
)


def test_front_back_split_preserves_edge_and_area():
    points = [(0, 0, -1), (1, 0, 1), (0, 1, 1)]
    assert _clip(points, True) == [(0, 0.5), (0, 0), (0.5, 0)]
    assert _clip(points, False) == [(0, 0.5), (0.5, 0), (1, 0), (0, 1)]


def test_mask_palette_and_explicit_contrast():
    assert palette("auto", "saved", "blue") == ("#1D4F91", "#F5F5F5")
    assert palette("auto", "yellow") == ("#D6A600", "#F5F5F5")
    assert palette("#D6A600") == ("#D6A600", "#000000")
    with pytest.raises(ValueError):
        palette("url(#image)")


@pytest.mark.parametrize(
    "mode,command", [("lines", " L "), ("arcs", " A "), ("curves", " C ")]
)
def test_circular_projection(mode, command):
    ring = [
        [math.cos(i * math.tau / 64), math.sin(i * math.tau / 64)] for i in range(64)
    ]
    ring.append(ring[0])
    assert command in contour([ring], Style(line_mode=mode))
    assert " A " not in contour([ring], Style(arc_tolerance_mm=0.000001))


@pytest.mark.parametrize("bad", [0, 0.00000099, 1.001, True, float("nan")])
def test_out_of_range_arc_tolerance(bad):
    with pytest.raises(ValueError):
        Style(arc_tolerance_mm=bad)


def test_reject_cache_markup_and_missing_data():
    ring = [[[0, 0], [0, 1], [1, 1], [0, 0]]]
    assert validate_faces([["C1", False, "#777777", ring]], {"C1"})
    for data in (
        [],
        [["C1", False, '"><script>', ring]],
        [["C1", False, "", [[[0, 0]]]]],
    ):
        with pytest.raises(ValueError):
            validate_faces(data, {"C1"})
