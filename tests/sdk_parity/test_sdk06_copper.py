from pathlib import Path

import pytest
from easyeda_powertoys import EasyEDAPcb
from easyeda_powertoys.eprj3 import compact


def project(tmp_path: Path):
    m = tmp_path / "p.eprj3"
    m.write_text(
        compact(
            {
                "profile": {
                    "boards": {"b": {"title": "x", "uuid": "b"}},
                    "pcbs": {"p": {"board": "b", "uuid": "p"}},
                }
            }
        )
    )

    def line(k, key, b):
        return compact({"type": k, "id": key}) + "||" + compact(b) + "|\n"

    boundary = [0, 0, "L", 1000, 0, 1000, 1000, 0, 1000, 0, 0]
    outer = [0, 0, "L", 100, 0, 100, 100, 0, 100, 0, 0]
    hole = [20, 20, "L", 80, 20, 80, 80, 20, 80, 20, 20]
    (tmp_path / "x.epcb2").write_text(
        line("DOCHEAD", "h", {"uuid": "p", "docType": "PCB"})
        + line(
            "POUR",
            "z",
            {
                "path": [boundary],
                "layerId": 1,
                "netName": "GND",
                "pourType": {"pourType": "SOLID", "fineness": 6},
            },
        )
        + line(
            "POURED",
            compact(["POURED", "z"]),
            {"pourFill": [{"fill": True, "strokeWidth": 0, "path": [outer, hole]}]},
        )
    )
    return m


def test_filled_polygons_include_drawn_edge_and_holes(tmp_path):
    from shapely import Point, Polygon

    p = EasyEDAPcb(project(tmp_path))
    (z,) = p.zones
    (shape,) = z.filled_polygons
    actual = Polygon(shape.points).buffer(0)
    assert actual.bounds == pytest.approx((-0.0762, -25.4762, 25.4762, 0.0762))
    assert not actual.covers(Point(12, -12))
    assert len(z.native_contours) == 2
    assert z.filled_polygons[0] is shape
    with pytest.raises(ValueError):
        _ = p.thickness
