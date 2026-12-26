import math

import pytest
from easyeda_powertoys.design import physical_pad
from easyeda_powertoys.fab.paths import Pose, aperture

MIL = 0.0254


def row(**changes):
    return {
        "num": "",
        "centerX": 30,
        "centerY": 10,
        "padAngle": 90,
        "layerId": 12,
        "specialPad": [],
        "defaultPad": {"padType": "RECT", "width": 30, "height": 20, "radius": 40},
        "plated": True,
        "hole": {"holeType": "SLOT", "width": 10, "height": 4},
        "relativeAngle": 90,
        "padOffsetX": 3,
        "padOffsetY": 1,
        "topSolderExpansion": 2,
        "bottomSolderExpansion": 1,
    } | changes


def physical(body):
    return physical_pad(
        "R1", "id", "GND", body, Pose(10, 20, 90, True), (1, 18, 26, 2), {}
    )


def test_bottom_special_land_and_asymmetric_masks():
    p = physical(
        row(
            specialPad=[
                {
                    "startLayer": 18,
                    "endLayer": 18,
                    "pad": {"padType": "ELLIPSE", "width": 12, "height": 8},
                }
            ]
        )
    )
    assert p.center == pytest.approx((10 + 10 * MIL, 20 - 30 * MIL))
    assert p.land(26).area == pytest.approx(math.pi * 6 * 4 * MIL**2, rel=0.0002)
    assert p.land(18).area == pytest.approx(
        (600 - (4 - math.pi) * 4**2) * MIL**2, rel=0.0002
    )
    assert p.hole.centroid.coords[0] == pytest.approx((10 + 11 * MIL, 20 - 33 * MIL))
    left, top, right, bottom = p.hole.bounds
    assert (right - left, bottom - top) == pytest.approx((4 * MIL, 10 * MIL))
    for side, width in [(1, 32), (2, 34)]:
        x, _, u, _ = p.opening_on(side).bounds
        assert u - x == pytest.approx(width * MIL)
    with pytest.raises(ValueError):
        p.opening_on(26)
    assert physical(row(unusedInnerLayers=[18])).layers == (1, 18, 2)


def test_ellipse_path_and_bad_radius():
    points = aperture(0, 0, 10, 4, 0, "ELLIPSE")
    assert max(x.x for x in points) == pytest.approx(5)
    assert all((v.x / 5) ** 2 + (v.y / 2) ** 2 == pytest.approx(1) for v in points)
    assert points[0] == points[-1]
    for bad in (-1, 101, True, float("nan")):
        with pytest.raises(ValueError):
            physical(
                row(
                    defaultPad={
                        "padType": "RECT",
                        "width": 10,
                        "height": 4,
                        "radius": bad,
                    }
                )
            )
    with pytest.raises(ValueError):
        physical(row(specialPad=[{"startLayer": 1, "endLayer": 18, "pad": {}}]))


def test_source_ownership_and_partial_geometry(tmp_path):
    from easyeda_powertoys import (
        AmbiguousLookupError,
        EasyEDAPcb,
        IncompleteGeometryError,
    )
    from easyeda_powertoys.eprj3 import compact

    path = tmp_path / "board.eprj3"
    path.write_text(
        compact(
            {
                "profile": {
                    "boards": {"b": {"title": "Board", "uuid": "b"}},
                    "pcbs": {"p": {"uuid": "p", "board": "b"}},
                }
            }
        )
    )
    items = []

    def record(kind, uid, **body):
        items.append(compact({"type": kind, "id": uid}) + "||" + compact(body) + "|\n")

    for lib in ("good", "bad"):
        record("DOCHEAD", lib, docType="FOOTPRINT", uuid=lib)
        for i in ("a", "b"):
            record(
                "PAD",
                i,
                **(
                    row()
                    if lib == "good"
                    else row(
                        defaultPad={"padType": "UNKNOWN", "width": 10, "height": 10}
                    )
                ),
            )
    record("DOCHEAD", "p", docType="PCB", uuid="p")
    for ref, lib in [("R1", "bad"), ("J1", "good"), ("U8", "good")]:
        record("COMPONENT", ref, layerId=1, x=0, y=0, angle=0)
        for key, value in [("Designator", ref), ("Footprint", lib)]:
            record("ATTR", ref + key, parentId=ref, key=key, value=value)
        for i in ("a", "b"):
            record("PAD_NET", compact(["PAD_NET", ref, "", i]), padNet="")
    (tmp_path / "p.epcb2").write_text("".join(items))
    pcb = EasyEDAPcb(path)
    assert pcb.pad("J1", "", local_id="a").local_id == "a"
    with pytest.raises(AmbiguousLookupError) as exc:
        pcb.pad("U8", "")
    assert len(exc.value.sources) == 2
    assert (
        pcb.by_source(pcb.pad("U8", "", local_id="b").source)
        is pcb.footprints[2].pads[1]
    )
    with pytest.raises(IncompleteGeometryError, match="R1"):
        pcb.pads()
    assert pcb.pad("J1", "", local_id="b").center == pytest.approx(
        (30 * MIL, -10 * MIL)
    )


@pytest.mark.parametrize(
    ("width", "height", "radius", "diameter"),
    [
        (100, 60, 12, 7.2),
        (80, 120, 50, 40),
        (24, 12, 15, 1.8),
        (24, 12, 3, 0.36),
        (24, 12, 100, 12),
    ],
)
def test_pro_41128_measured_roundrect(width, height, radius, diameter):
    from easyeda_powertoys.fab.paths import PlacedPad, film_spec

    spec = {"padType": "RECT", "width": width, "height": height, "radius": radius}
    assert film_spec(spec)["radius"] == pytest.approx(diameter / 2)
    pad = PlacedPad("U1", "p", "", row(defaultPad=spec, hole=None), Pose(), (1, 2), {})
    area = (width * height - (4 - math.pi) * (diameter / 2) ** 2) * MIL**2
    assert pad.land(1).area == pytest.approx(area, abs=0.001 * (diameter * MIL) ** 2)
    assert pad.path_bounds() == pytest.approx(pad.land(1).bounds)
    assert pad.film_land(1).equals(pad.land(1))
    assert pad.film_opening_on(2).equals(pad.opening_on(2))
    assert spec["radius"] == radius


def test_pro_41128_ellipse_and_nominal_land_are_distinct():
    from easyeda_powertoys.fab.paths import PlacedPad

    p = PlacedPad(
        "",
        "id",
        "",
        row(defaultPad={"padType": "ELLIPSE", "width": 64, "height": 108}),
        Pose(),
        (1, 2),
        {},
    )
    assert p.land(1).area == pytest.approx(math.pi * 32 * 54 * MIL**2, rel=0.0002)
    assert p.film_land(1).area == pytest.approx(math.pi * 32**2 * MIL**2, rel=0.0002)
    assert p.film_opening_on(1).area == pytest.approx(
        math.pi * 34**2 * MIL**2, rel=0.0003
    )
