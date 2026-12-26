"""Project font records. Build a small test face without installing a system font."""

import itertools
import json
import math

import pytest


def test_invalid_request_does_not_require_font_tools(tmp_path):
    from easyeda_powertoys.fab.typeface import text_cache

    for size in (0, -1, math.nan, math.inf, True):
        with pytest.raises(ValueError, match="size"):
            text_cache(tmp_path / "unused.ttf", "X", size)
    for text in ("", "\n", "\t", "  ", "a\nb"):
        with pytest.raises(ValueError, match="text"):
            text_cache(tmp_path / "unused.ttf", text, 30)


@pytest.fixture
def face(tmp_path):
    pytest.importorskip("fontTools")
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    def glyph(*rings):
        p = TTGlyphPen(None)
        for first, *pts in rings:
            p.moveTo(first)
            for xy in pts:
                if len(xy) == 4:
                    p.qCurveTo(xy[:2], xy[2:])
                else:
                    p.lineTo(xy)
            p.closePath()
        return p.glyph()

    outline = glyph([(50, 0), (50, 700), (550, 700), (550, 600), (150, 600), (150, 0)])
    hollow = glyph(
        [(0, 0), (0, 800), (300, 900, 600, 800), (600, 0)],
        [(200, 300), (400, 300), (400, 500), (200, 500)],
    )
    glyphs = {".notdef": glyph(), "space": glyph(), "F": outline, "O": hollow}
    font = FontBuilder(1000, isTTF=True)
    font.setupGlyphOrder(list(glyphs))
    font.setupCharacterMap({32: "space", ord("F"): "F", ord("O"): "O"})
    font.setupGlyf(glyphs)
    font.setupHorizontalMetrics({k: (600, 50 if k == "F" else 0) for k in glyphs})
    font.setupHorizontalHeader(ascent=900, descent=-100)
    font.setupNameTable(
        {
            "familyName": "Example",
            "styleName": "Bold",
            "fullName": "Example Bold",
            "psName": "Example-Bold",
        }
    )
    font.setupOS2(
        sTypoAscender=900, sTypoDescender=-100, usWinAscent=900, usWinDescent=100
    )
    font.setupPost(isFixedPitch=1)
    file = tmp_path / "unrelated.ttf"
    font.save(file)
    return file


def unpack(path):
    assert path[2] == "L" and path[:2] == path[-2:]
    flat = path[:2] + path[3:]
    return list(zip(flat[::2], flat[1::2], strict=True))


def area(points):
    return sum(a * d - b * c for (a, b), (c, d) in itertools.pairwise(points)) / 2


def test_native_cache_units_winding_and_baseline(face):
    from easyeda_powertoys.fab.typeface import text_cache

    key, body = text_cache(face, "F O", 30)
    assert key == '["F O","Example Bold",3,10,0,0,0,0]'
    assert set(body) == {"width", "height", "path"}
    assert body["width"] == 54 and body["height"] == 30
    f, outer, inner = map(unpack, body["path"])
    assert area(f) > 0 and area(outer) > 0 and area(inner) < 0
    assert min(x for x, y in outer) == 3.6
    assert max(y for x, y in f if x > 1.5) == 2.4
    assert min(y for x, y in f if x > 1.5) == 2.1
    assert min(y for x, y in f) == 0.3
    assert json.loads(text_cache(face, "F", 34.6457)[0])[2] == 3.46457
    with pytest.raises(ValueError, match="U\\+005A"):
        text_cache(face, "FZ", 30)


def test_sub_micron_curve_error(face):
    from easyeda_powertoys.fab.typeface import text_cache

    points = unpack(text_cache(face, "O", 100)[1]["path"][0])

    def distance(p, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        t = max(
            0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy))
        )
        return math.dist(p, (a[0] + dx * t, a[1] + dy * t))

    for i in range(101):
        t = i / 100
        exact = 6 * t, 9 + 2 * t * (1 - t)
        assert (
            min(distance(exact, a, b) for a, b in itertools.pairwise(points)) * 0.254
            < 0.001
        )


def test_real_silk_review_distinguishes_reading_side_and_clipping(face):
    from easyeda_powertoys.fab.paths import Pose
    from easyeda_powertoys.fab.typeface import silk_match, silk_paths
    from shapely import Polygon, box
    from shapely.affinity import scale

    row = {
        "text": "F",
        "origin": "CENTER_MIDDLE",
        "fontFamily": "Example",
        "bold": True,
        "italic": False,
        "reverse": False,
        "mirror": False,
        "fontSize": 50,
        "layerId": 4,
    }
    paths = silk_paths(face, row, Pose(1, 2))
    expected = Polygon([v[:2] for v in paths[0]])
    assert expected.bounds[0] < 1 < expected.bounds[2]
    assert silk_match(paths, expected)["iou"] == pytest.approx(1)
    assert silk_match(paths, scale(expected, -1, 1, origin=(1, 2)))["iou"] < 0.5
    assert silk_match(paths, box(0, 0, 1, 3))["iou"] < 0.5
    assert silk_match(paths, Polygon())["iou"] == 0
    for change in (
        {"fontFamily": "Other"},
        {"bold": False},
        {"italic": True},
        {"reverse": True},
    ):
        with pytest.raises(ValueError):
            silk_paths(face, {**row, **change}, Pose(1, 2))


def test_font_and_threshold_are_explicit_and_bound_to_artwork():
    from easyeda_powertoys.inspection import inspect_design

    for params in (
        {"silk_font": "a"},
        {"silk_font": "a", "minimum_silk_iou": 0.8},
        {"artwork": True, "minimum_silk_iou": 0.85},
        {"artwork": True, "silk_font": "a", "minimum_silk_iou": float("nan")},
    ):
        with pytest.raises(ValueError):
            inspect_design("m", "c", "f", **params)


def test_bottom_silk_reflects_after_rotation_in_board_coordinates(face):
    from easyeda_powertoys.fab.paths import Pose
    from easyeda_powertoys.fab.typeface import silk_paths

    label = {
        "origin": "CENTER_MIDDLE",
        "fontFamily": "Example",
        "bold": 1,
        "text": "FO",
        "fontSize": 35,
    }
    for angle in (0, 45, 90, 180, 270):
        pose = Pose(7, 11, angle)
        a = silk_paths(face, {**label, "layerId": 3}, pose)
        b = silk_paths(face, {**label, "layerId": 4}, pose)
        for p, q in zip(a, b, strict=True):
            for u, v in zip(p, q, strict=True):
                assert v.x == pytest.approx(14 - u.x)
                assert v.y == pytest.approx(u.y)


def test_new_silk_uses_an_explicit_face_without_storing_file_paths(face):
    pytest.importorskip("shapely")
    from easyeda_powertoys.design import Design

    board = Design({"p": [({"type": "DOCHEAD"}, {"docType": "PCB", "uuid": "p"})]})
    uid = board.add_silk_text("FO", (1, 2), layer=4, font_path=face)
    (label,) = [b for h, b in board.doc if h.get("id") == uid]
    assert label["fontFamily"] == "Example"
    assert label["bold"] and not label["mirror"]
    assert str(face) not in str(board.doc)
    # Compare native JSON types as well as values. True == 1 in Python.
    alternate = Design({"p": [({"type": "DOCHEAD"}, {"docType": "PCB", "uuid": "p"})]})
    other = alternate.add_silk_text("FO", (1, 2), layer=4, mirror=False)
    alternate.silkscreen(other, font_family="Example", bold=True)
    (edited,) = [b for h, b in alternate.doc if h.get("id") == other]
    assert json.dumps(label, sort_keys=True) == json.dumps(edited, sort_keys=True)
    before = board.fork()
    for bad in ({"font_family": "Other"}, {"origin": "LEFT_BOTTOM"}):
        with pytest.raises(ValueError):
            board.add_silk_text("F", (1, 2), font_path=face, **bad)
    with pytest.raises(ValueError, match="glyph"):
        board.add_silk_text("X", (1, 2), font_path=face)
    assert board.docs == before.docs and board.ticket == before.ticket


@pytest.mark.parametrize(
    "horizontal,dx", [("LEFT", 0), ("CENTER", 300), ("RIGHT", 600)]
)
@pytest.mark.parametrize("vertical,dy", [("BOTTOM", 0), ("MIDDLE", 500), ("TOP", 1000)])
def test_silk_anchor_uses_font_metrics_before_rotation(
    face, horizontal, dx, vertical, dy
):
    from easyeda_powertoys.fab.paths import Pose, bounds
    from easyeda_powertoys.fab.typeface import silk_paths

    label = {
        "text": "F",
        "origin": f"{horizontal}_{vertical}",
        "fontFamily": "Example Bold",
        "fontSize": 100,
    }
    scale = 2.54 / 1000
    for layer, sign in ((3, -1), (4, 1)):
        paths = silk_paths(face, {**label, "layerId": layer}, Pose(7, 11, 90))
        xs = [7 + sign * scale * (y - dy) for y in (100, 800)]
        ys = [11 - scale * (x - dx) for x in (50, 550)]
        assert bounds(paths) == pytest.approx((min(xs), min(ys), max(xs), max(ys)))


def test_unsupported_label_does_not_drop_other_text_or_copper(face):
    from easyeda_powertoys.fab import FabView

    label = {
        "text": "F",
        "origin": "LEFT_BOTTOM",
        "fontFamily": "Example Bold",
        "fontSize": 50,
        "layerId": 3,
        "x": 20,
        "y": 20,
        "angle": 0,
    }
    records = {
        ("LAYER", '["LAYER",1]'): {"use": True},
        ("LAYER", '["LAYER",2]'): {"use": True},
        ("LAYER", '["LAYER",3]'): {"use": True},
        ("STRING", "good"): label,
        ("STRING", "bad"): {**label, "text": "X"},
        ("LINE", "wire"): {
            "layerId": 1,
            "width": 3,
            "startX": 10,
            "endX": 20,
            "startY": 0,
            "endY": 0,
        },
    }
    view = FabView._build(
        records, {}, footprint=False, allow_missing_outline=True, silk_font=face
    )
    assert [item.source for item in view.layers["TOP_SILK"]] == ["good"]
    assert [item.source for item in view.layers["TOP"]] == ["wire"]
    (issue,) = view.silk_issues
    assert issue["id"] == "bad" and issue["side"] == "top"
    assert "Missing glyph" in issue["reason"]


@pytest.mark.parametrize("missing", [False, True])
@pytest.mark.parametrize("empty_legend", [False, True])
def test_silk_image_preserves_labels_and_independent_layer_failures(
    face, missing, empty_legend, monkeypatch, tmp_path
):
    import hashlib

    pytest.importorskip("gerbonara")
    from easyeda_powertoys import artwork, delivery
    from easyeda_powertoys.fab import FabView
    from shapely import box

    label = {
        "text": "F",
        "origin": "LEFT_BOTTOM",
        "fontFamily": "Example Bold",
        "fontSize": 50,
        "layerId": 4,
        "x": 20,
        "y": 20,
        "angle": 0,
        "mirror": True,
    }
    rows = {
        ("LAYER", '["LAYER",3]'): {"use": True},
        ("LAYER", '["LAYER",4]'): {"use": True},
        ("IMAGE", "logo"): {"layerId": 3},
        ("STRING", "good"): label,
        ("STRING", "bad"): dict(label, reverse=True),
    }
    view = FabView._build(
        rows, {}, footprint=False, allow_missing_outline=True, silk_font=face
    )
    assert view.diagnostics == ["No board outline. Unclipped drawing."]
    pads = {"U1.1": box(0, 0, 1, 1), "U1.2": box(2, 0, 3, 1)}
    paste = pads["U1.1"] if missing else pads["U1.1"] | pads["U1.2"]
    layer = {
        "missing_traces": [],
        "missing_pads": [],
        "missing_vias": [],
        "copper_missing_mm2": 0,
        "copper_extra_mm2": 0,
        "silk_mask_overlap": 0,
        "stencil": None,
        "areas": {} if empty_legend else {"silk": 100},
    }
    result = {
        "layers": {
            "top": dict(layer, stencil=artwork.aperture_map(paste, pads)),
            "bottom": layer,
        }
    }

    def ink(archive, side, kind):
        assert not empty_legend and (side, kind) == ("bottom", "silk")
        return box(-5, -5, 5, 5)

    monkeypatch.setattr(artwork, "film_geometry", ink)
    with pytest.raises(delivery.ArtworkConflict) as conflict:
        delivery._check_layer_results(
            result,
            view,
            tmp_path,
            face,
            hashlib.sha256(face.read_bytes()).hexdigest(),
            0.99,
        )
    data = conflict.value.review
    assert data["layers"]["bottom"] == layer
    assert data["layers"]["top"]["stencil"]["missing"] == (["U1.2"] if missing else [])
    issues = conflict.value.conflicts
    assert issues.get("top", {}).get("stencil_missing", []) == (
        ["U1.2"] if missing else []
    )
    unsupported = issues["silk"]["unsupported"]
    assert [(item["id"], item["side"]) for item in unsupported[:2]] == [
        ("logo", "top"),
        ("bad", "bottom"),
    ]
    assert unsupported[0]["reason"] == "unsupported IMAGE"
    if empty_legend:
        assert not issues["silk"]["labels"]
        assert unsupported[2]["id"] == "good" and unsupported[2]["side"] == "bottom"
        assert "silk film" in unsupported[2]["reason"]
    else:
        assert len(unsupported) == 2
        assert issues["silk"]["labels"][0]["id"] == "good"


def test_unsupported_images_are_never_silently_dropped():
    from easyeda_powertoys.fab import FabView

    rows = {
        ("IMAGE", "mark"): {"layerId": 3},
        ("IMAGE", "copper"): {"layerId": 1},
        ("TEARDROP", "drop"): {"layerId": 3},
    }
    default = FabView._build(rows, {}, footprint=True)
    assert len(default.diagnostics) == 3 and not default.silk_issues
    strict = FabView._build(rows, {}, footprint=True, review_silk=True)
    assert strict.diagnostics == [
        "copper: unsupported IMAGE",
        "drop: unsupported TEARDROP",
    ]
    assert strict.silk_issues == [
        {"id": "mark", "side": "top", "reason": "unsupported IMAGE"}
    ]


def test_silk_image_on_flipped_component_uses_physical_side_without_font(tmp_path):
    from easyeda_powertoys import delivery
    from easyeda_powertoys.fab import FabView

    rows = {
        ("COMPONENT", "c"): {"layerId": 2, "x": 0, "y": 0, "angle": 0},
        ("ATTR", "ref"): {"parentId": "c", "key": "Designator", "value": "U1"},
        ("ATTR", "lib"): {"parentId": "c", "key": "Footprint", "value": "fp"},
    }
    libs = {"fp": {("IMAGE", "logo"): {"layerId": 3}}}
    view = FabView._build(rows, libs, footprint=True, review_silk=True)
    assert not view.diagnostics
    with pytest.raises(delivery.ArtworkConflict) as conflict:
        delivery._check_layer_results({"layers": {}}, view, tmp_path, None, None, 0.99)
    (issue,) = conflict.value.conflicts["silk"]["unsupported"]
    assert issue == {"id": "U1/logo", "side": "bottom", "reason": "unsupported IMAGE"}
