import inspect

import pytest
from easyeda_powertoys import BoundingBox, GrArc, GrLine, NetRef, Segment, Via, Zone


@pytest.mark.parametrize(
    "method,result",
    [
        (NetRef.with_ordinal, "'NetRef'"),
        (NetRef.resolve_name, "'NetRef'"),
        (Via.get_bounds, "'BoundingBox'"),
        (GrArc.mid.fget, "tuple[float, float]"),
        (GrLine.to_svg, "Any"),
        (Segment.to_svg, "List[str]"),
        (Zone.to_svg, "List[str]"),
    ],
)
def test_detached_signature_and_results(method, result):
    assert inspect.signature(method).return_annotation == result


def test_zone_placement_and_via_optional_machining():
    from easyeda_powertoys.pad import DrillProps, FrontBackOptBool
    from easyeda_powertoys.pcb_objects import (
        PlacementSourceType,
        ZonePlacement,
        ZonePlacementLink,
    )

    zone = Zone(
        placement=ZonePlacement(
            True,
            PlacementSourceType.SHEETNAME,
            "/sub",
            link=ZonePlacementLink("id", routing=True),
        )
    )
    assert zone.placement.link.routing and zone.placement.source == "/sub"
    via = Via(
        1, 2, 0.8, 0.3, tenting=FrontBackOptBool(True, False), backdrill=DrillProps(0.4)
    )
    assert via.tenting.front and via.backdrill.size == 0.4
    assert via.get_bounds() == BoundingBox(0.6, 1.6, 1.4, 2.4)


def test_arc_compatibility_and_analytic_envelopes():
    from easyeda_powertoys import Arc, BoundingBox

    arc = Arc(0, 0, 1, 1, 2, 0, 0.2, "F.Cu")
    assert arc.get_bounds().min_y == pytest.approx(-0.07071067811865475)
    assert arc.physical_bounds() == BoundingBox(-0.1, -0.1, 2.1, 1.1)
    arc.width = 0
    assert arc.get_bounds() == BoundingBox()
