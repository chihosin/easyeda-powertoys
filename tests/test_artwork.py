"""Read EasyEDA Pro rectangle flashes in board coordinates."""

from io import BytesIO
from math import sqrt
from zipfile import ZipFile

import pytest

pytest.importorskip("gerbonara")
pytest.importorskip("shapely")

from easyeda_powertoys.artwork import aperture_map, film_geometry
from shapely import Polygon, box

TOP_COPPER = ("top", "copper", "TopLayer", "GTL")
LAYERS = [
    TOP_COPPER,
    ("top", "mask", "TopSolderMaskLayer", "GTS"),
    ("top", "paste", "TopPasteMaskLayer", "GTP"),
    ("bottom", "copper", "BottomLayer", "GBL"),
    ("bottom", "mask", "BottomSolderMaskLayer", "GBS"),
    ("bottom", "paste", "BottomPasteMaskLayer", "GBP"),
]


def film(layer, angle, commands):
    side, kind, name, ext = layer
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr(
            f"Gerber_{name}.{ext}",
            f"""G04 Layer: {name}*
%FSLAX45Y45*%
%MOMM*%
%AMRect*21,1,$1,$2,0,0,$3*%
%ADD10Rect,2.0X1.0X{angle}*%
%ADD11R,3.0X3.0*%
{commands}
M02*
""",
        )
    return film_geometry(data, side, kind)


def land(x, dx, dy):
    """2 mm by 1 mm land at (x, -3) along the given board-space unit vector."""
    return Polygon(
        [
            (x + a * dx - b * dy, -3 + a * dy + b * dx)
            for a, b in ((1, 0.5), (-1, 0.5), (-1, -0.5), (1, -0.5))
        ]
    )


DIAGONAL = 1 / sqrt(2)


@pytest.mark.parametrize("layer", LAYERS, ids=[row[3] for row in LAYERS])
@pytest.mark.parametrize(
    "angle,dx,dy",
    [
        (0, 1, 0),
        (45, DIAGONAL, -DIAGONAL),
        (-45, DIAGONAL, DIAGONAL),
        (90, 0, -1),
        (135, -DIAGONAL, -DIAGONAL),
    ],
    ids=["0", "45", "-45", "90", "135"],
)
def test_rectangle_dark_and_clear_flashes(layer, angle, dx, dy):
    image = film(
        layer,
        angle,
        """D10*
X200000Y300000D03*
D11*
X600000Y300000D03*
%LPC*%
D10*
X600000Y300000D03*""",
    )
    cutout = box(4.5, -4.5, 7.5, -1.5).difference(land(6, dx, dy))
    expected = land(2, dx, dy).union(cutout)
    assert image.symmetric_difference(expected).area < 1e-12


def test_missing_and_misrotated_copper_remain_visible():
    image = film(TOP_COPPER, 45, "D10*\nX200000Y300000D03*")
    targets = {
        "A.1": land(2, DIAGONAL, DIAGONAL),
        "A.2": land(6, DIAGONAL, -DIAGONAL),
    }
    result = aperture_map(image, targets)
    assert result["missing"] == ["A.2"]
    assert result["targets"]["A.1"]["uncovered_area"] == pytest.approx(1.0)
    assert result["missing_area"] == pytest.approx(3.0)


def inner_archive(order="1,15,16,2,3,4", *, layers=(1, 2), swapped=False):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for ordinal in layers:
            archive.writestr(
                f"Gerber_InnerLayer{ordinal}.G{ordinal}",
                f"""G04 Layer: InnerLayer{3 - ordinal if swapped else ordinal}*
G04 Layer Configs: {order}*
%FSLAX45Y45*%
%MOMM*%
%ADD10C,1.0*%
D10*
X{ordinal}00000Y00000D03*
M02*
""",
            )
    return data


def test_inner_films_bind_to_physical_stack_and_refuse_missing_or_ambiguous_inputs():
    from easyeda_powertoys import EasyEDAError
    from easyeda_powertoys.artwork import inner_copper

    stack = (1, 15, 16, 2)
    images = inner_copper(inner_archive(), stack)
    assert list(images) == [15, 16]
    assert images[15].centroid.x == pytest.approx(1)
    assert images[16].centroid.x == pytest.approx(2)
    with pytest.raises(EasyEDAError, match="layer header"):
        inner_copper(inner_archive(swapped=True), stack)
    for order in ("1,16,15,2", "1,15,15,16,2", "1,15,2", ""):
        with pytest.raises(EasyEDAError, match="stack"):
            inner_copper(inner_archive(order), stack)
    for ordinals in ((1,), (1, 2, 3), (1, 3)):
        with pytest.raises(ValueError, match="inner"):
            inner_copper(inner_archive(layers=ordinals), stack)
    with pytest.raises(ValueError, match="inner"):
        inner_copper(inner_archive(), (1, 2))


def test_legend_patches_even_when_the_total_overlap_is_tiny():
    from easyeda_powertoys.artwork import overlap_patches

    mask = box(0, 0, 2, 1)
    legend = box(1.9999, 0, 3, 1).union(box(-1, 0, 0.2, 1))
    hits = overlap_patches(mask.intersection(legend))
    assert len(hits) == 2
    assert sum(x["area_mm2"] for x in hits) == pytest.approx(0.2001)
    assert hits[0]["bounds"] == pytest.approx((0, 0, 0.2, 1))
    assert hits[1]["xy"] == pytest.approx((1.99995, 0.5))
    assert not overlap_patches(mask.intersection(box(2, 0, 3, 1)))


def test_strict_review_locates_each_failing_side_without_issuing_artwork():
    from easyeda_powertoys.artwork import overlap_patches
    from easyeda_powertoys.delivery import ArtworkConflict, require_clean_layers

    clean = {
        "missing_traces": [],
        "missing_vias": [],
        "missing_pads": [],
        "copper_missing_mm2": 0,
        "copper_extra_mm2": 0,
        "silk_mask_overlap": None,
        "stencil": None,
    }
    require_clean_layers({"top": clean})
    patches = overlap_patches(box(1, 1, 2, 2))
    with pytest.raises(ArtworkConflict) as exc:
        require_clean_layers(
            {
                "top": clean | {"silk_mask_overlap": 1, "silk_mask_hits": patches},
                "bottom": clean
                | {
                    "missing_traces": ["t"],
                    "stencil": {"shared": [], "missing": ["R1.2"]},
                },
            }
        )
    assert exc.value.conflicts == {
        "top": {"silk_mask_overlap": 1, "silk_mask_hits": patches},
        "bottom": {"missing_traces": ["t"], "stencil_missing": ["R1.2"]},
    }


def test_slot_axes_survive_excellon_and_competing_matches():
    from dataclasses import replace

    from easyeda_powertoys.artwork import drill_geometry, drill_operations
    from easyeda_powertoys.delivery import match_drills

    def slot(row, unit="METRIC,LZ,0000.00000", tool="0.600"):
        data = BytesIO()
        with ZipFile(data, "w") as z:
            z.writestr(
                "Drill_PTH_Through.DRL",
                f";TYPE=PLATED\n;Layer: PTH_Through\nM48\n{unit}\nT01C{tool}\n%\nT01\n{row}\nM30\n",
            )
        return drill_geometry(data, "plated"), drill_operations(data, "plated")[0]

    bounds, a = slot("X1.0Y1.0G85X2.0Y2.0")
    other, b = slot("X1.0Y2.0G85X2.0Y1.0")
    assert bounds == other
    assert match_drills(bounds, other)["count"] == 1
    with pytest.raises(ValueError, match="Drill"):
        match_drills(bounds, [a])
    assert a.ends == ((1, -1), (2, -2))
    assert match_drills([a], [slot("X2.0Y2.0G85X1.0Y1.0")[1]])["count"] == 1
    inch = slot("X1.0Y1.0", "INCH,LZ,00.0000", "0.020")[1]
    assert inch.ends == ((25.4, -25.4),)
    assert inch.diameter == pytest.approx(0.508)

    def shift(dx):
        return replace(a, ends=tuple((x + dx, y) for x, y in a.ends))

    for hits in [
        [],
        [a, a],
        [b],
        [shift(0.1)],
        [replace(a, plated=False)],
        [replace(a, diameter=0.61)],
        [replace(a, ends=((1.5, -1.5),), diameter=1.6)],
    ]:
        with pytest.raises(ValueError, match="Drill"):
            match_drills([a], hits)
    assert match_drills([a, shift(0.003)], [shift(0.001), shift(-0.003)])["count"] == 2


def test_variant_stencil_preserves_window_identity_and_excludes_intentional_gaps():
    from easyeda_powertoys.delivery import ArtworkConflict, require_clean_layers

    pads = {"R1.1": land(2, 1, 0), "R2.1": land(6, 1, 0), "TP1.1": land(10, 1, 0)}
    paste = film(LAYERS[2], 0, "D10*\nX200000Y300000D03*")
    omitted = {"R2.1", "TP1.1"}
    plain = aperture_map(paste, pads)
    assert plain["missing"] == ["R2.1", "TP1.1"]
    good = aperture_map(paste, pads, omitted=omitted)
    assert good["omitted"] == ["R2.1", "TP1.1"]
    assert good["missing"] == good["unexpected"] == []
    assert good["missing_area"] == 0
    absent = aperture_map(Polygon(), pads, omitted=omitted)
    assert absent["missing"] == ["R1.1"]
    with pytest.raises(ValueError):
        aperture_map(paste, pads, omitted={"unknown"})
    wrong = aperture_map(pads["R2.1"], pads, omitted=omitted)
    assert wrong["missing"] == ["R1.1"]
    assert wrong["unexpected"] == ["R2.1"]
    shared = aperture_map(box(1, -3.5, 7, -2.5), pads, omitted=omitted)
    assert shared["shared"] == [["R1.1", "R2.1"]]
    assert shared["targets"]["R2.1"]["windows"] == [0]
    layer = {
        "missing_traces": [],
        "missing_pads": [],
        "missing_vias": [],
        "copper_missing_mm2": 0,
        "copper_extra_mm2": 0,
        "silk_mask_overlap": 0,
    }
    require_clean_layers({"top": dict(layer, stencil=good)})
    extra = aperture_map(pads["R1.1"] | pads["TP1.1"], pads, omitted=omitted)
    with pytest.raises(ArtworkConflict) as conflict:
        require_clean_layers({"top": dict(layer, stencil=extra)})
    assert conflict.value.conflicts == {"top": {"stencil_unexpected": ["TP1.1"]}}
