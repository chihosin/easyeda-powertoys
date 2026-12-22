import math

import pytest


def records():
    return {
        ("LAYER", '["LAYER",15]'): {"use": True, "layerType": "PLANE"},
        ("LAYER_FILL", '["LAYER_FILL",15]'): {
            "fill": [
                {
                    "id": "f",
                    "layerId": 15,
                    "width": 0,
                    "netName": "GND",
                    "path": [
                        [0, 0, "L", 200, 0, 200, 100, 0, 100, 0, 0],
                        [30, 50, "ARC", 1800, 70, 50, "ARC", 1800, 30, 50],
                    ],
                }
            ]
        },
    }


def test_plane_geometry_and_authored_hole():
    from easyeda_powertoys.plane import plane_shape, planes
    from shapely import Point

    (plane,) = planes(records())
    assert plane.path[1][3] == 180
    area = plane_shape(plane)
    assert not area.covers(Point(1.27, -1.27))
    assert area.area == pytest.approx((20000 - 400 * math.pi) * 0.0254**2, abs=0.001)
    assert area.bounds == pytest.approx((0, -2.54, 5.08, 0))


@pytest.mark.parametrize(
    "fault", ["layer", "duplicate", "shape", "style", "angle", "missing", "empty_net"]
)
def test_unsupported_plane_evidence_is_refused(fault):
    from easyeda_powertoys.plane import plane_shape, planes

    doc = records()
    first = next(v["fill"] for k, v in doc.items() if k[0] == "LAYER_FILL")
    if fault == "layer":
        first[0]["layerId"] = 16
    if fault == "duplicate":
        first.append(first[0])
    if fault == "shape":
        first[0]["path"][0][-1] = 5
    if fault == "style":
        first[0]["fillStyle"] = "HATCH"
    if fault == "angle":
        first[0]["path"][1][3] = 3600
    if fault == "missing":
        del doc["LAYER", '["LAYER",15]']
    if fault == "empty_net":
        first[0]["netName"] = ""
    with pytest.raises(ValueError):
        for plane in planes(doc):
            plane_shape(plane)


def test_round_end_slot_has_no_square_corners():
    from easyeda_powertoys.design import path_points
    from shapely import Polygon

    slot = Polygon(path_points(["R", 20, -10, 40, 100, 0, 20]))
    assert slot.area == pytest.approx((40 * 60 + math.pi * 400) * 0.0254**2, abs=0.001)
    assert slot.bounds == pytest.approx((0.508, 0.254, 1.524, 2.794))
    with pytest.raises(ValueError):
        path_points(["R", 20, -10, 40, 100, 0, 20.1])


def test_real_layer_fill_in_fabrication_view_and_native_binding():
    from easyeda_powertoys.fab import FabView
    from easyeda_powertoys.plane import document_planes

    data = records()
    for n, kind in [(1, "TOP"), (2, "BOTTOM"), (11, "BOARD_OUTLINE"), (16, "SIGNAL")]:
        data["LAYER", f'["LAYER",{n}]'] = {"use": True, "layerType": kind}
    data["POLY", "edge"] = {
        "path": ["R", 0, 100, 300, 150, 0, 0],
        "layerId": 11,
        "width": 0,
    }
    view = FabView.from_records(data, {})
    (item,) = view.layers["INNER_15"]
    assert item.source == "f" and item.net == "GND" and len(item.paths) == 2
    assert any(v.angle == 180 for v in item.paths[1])
    doc = [({"type": t, "id": k}, v) for (t, k), v in data.items()]
    before = document_planes(doc)
    data["LAYER_FILL", '["LAYER_FILL",15]']["fill"][0]["path"][0][3] = 180
    assert before != document_planes(doc)
