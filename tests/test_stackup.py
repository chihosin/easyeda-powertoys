"""Dimensioned four-layer cases. All generated input coordinates are in mil."""

import json

import pytest
from easyeda_powertoys.copper import CopperBoard, Trace, Via
from easyeda_powertoys.design import Design, Pad
from easyeda_powertoys.geometry import features, reference_coverage
from easyeda_powertoys.measurements import metal, trace_path
from easyeda_powertoys.stackup import Stackup
from shapely import Point, Polygon, box

LAYERS = (1, 15, 16, 2)


def source():
    doc = [({"type": "DOCHEAD"}, {"docType": "PCB", "uuid": "pcb"})]
    for index, (layer, kind) in enumerate(
        (
            (1, "TOP"),
            (361, "SUBSTRATE"),
            (15, "PLANE"),
            (362, "SUBSTRATE"),
            (16, "SIGNAL"),
            (363, "SUBSTRATE"),
            (2, "BOTTOM"),
        )
    ):
        doc.append(
            (
                {"type": "LAYER", "id": json.dumps(["LAYER", layer])},
                {"layerType": kind, "use": kind != "SUBSTRATE"},
            )
        )
        doc.append(
            (
                {"type": "LAYER_PHYS", "id": json.dumps(["LAYER_PHYS", layer])},
                {"zIndex": index, "thickness": 10 if kind == "SUBSTRATE" else 1},
            )
        )
    doc.append(
        (
            {"type": "POLY", "id": "outline"},
            {"layerId": 11, "path": ["R", 0, 0, 500, 500, 0, 10]},
        )
    )
    return doc


def test_physical_order_and_spacing():
    doc = source()
    stack = Stackup.read(doc)
    assert stack.layers == LAYERS and stack.types == (
        "TOP",
        "PLANE",
        "SIGNAL",
        "BOTTOM",
    )
    assert stack.span(15, 2) == (15, 16, 2)
    assert stack.separation(2, 1) == pytest.approx(33 * 0.0254)
    with pytest.raises(ValueError, match="Invalid span"):
        stack.span(2, 15)
    doc[2][1]["zIndex"] = 81
    with pytest.raises(ValueError, match="order"):
        Stackup.read(doc)


def test_stackup_tie_requires_native_order():
    doc = source()
    doc[6][1]["zIndex"] = doc[4][1]["zIndex"]
    with pytest.raises(ValueError, match="order"):
        Stackup.read(doc)
    rows = [
        dict(
            doc[i + 1][1],
            layerId=json.loads(doc[i][0]["id"])[1],
            layerType=doc[i][1]["layerType"],
        )
        for i in range(1, 15, 2)
    ]
    stack = Stackup.read(doc, {"unit": "mil", "layers": rows})
    assert stack.layers == LAYERS
    rows[1], rows[2] = rows[2], rows[1]
    with pytest.raises(ValueError, match="dielectric"):
        Stackup.read(doc, {"unit": "mil", "layers": rows})


def test_missing_dielectric_or_wrong_pcb():
    doc = source()
    doc.pop(8)
    with pytest.raises(ValueError, match="dielectric"):
        Stackup.read(doc)
    with pytest.raises(ValueError, match="board"):
        CopperBoard.from_report(Design({"pcb": doc}), {"pcb": "other"})


@pytest.mark.parametrize(
    "changes", [{"endLayer": 16}, {"viaType": "BLIND"}, {"unusedInnerLayers": [1]}]
)
def test_unverified_span_refused(changes):
    doc = source()
    doc.append(({"type": "VIA", "id": "hole42"}, {"viaType": "NORMAL", **changes}))
    with pytest.raises(ValueError, match="hole42|unusedInnerLayers"):
        CopperBoard.from_saved(Design({"pcb": doc}))


def test_reference_splits_do_not_create_false_connections():
    stack = Stackup.read(source())
    board = CopperBoard(
        [],
        [Trace("D", 1, 0.2, (0, 0), (10, 0))],
        [],
        [
            ("G", 15, box(-1, -1, 4, 1)),
            ("G", 15, box(6, -1, 11, 1)),
            ("G", 2, box(-1, -1, 11, 1)),
        ],
        box(-1, -1, 11, 1),
        stack,
    )
    with pytest.raises(ValueError, match="reference layer"):
        reference_coverage(board, board.traces, "G")
    gap = reference_coverage(board, board.traces, "G", reference_layers={1: 15})[1]
    assert gap["missing_length"] == pytest.approx(2)
    assert gap["missing_area"] == pytest.approx(0.4)
    assert len(board.audit()["disconnected"]["G"]) == 3
    board.vias.extend([Via("G", (x, 0.65), 0.5, 0.25) for x in (2, 8)])
    assert not board.audit()["disconnected"]
    assert metal(board, "G", 15).distance(Point(2, 0.65)) > 0.124
    assert not [f for f in features(board) if f.kind == "opening" and 15 in f.layers]


def test_insulated_drill_cuts_inner_copper():
    stack = Stackup.read(source())
    hole = Point(5, 0).buffer(0.4)
    pad = Pad("MH", "1", "", LAYERS, (5, 0), Polygon(), Polygon(), hole, False)
    board = CopperBoard(
        [pad], [Trace("N", 16, 0.2, (0, 0), (10, 0))], [], [], box(-1, -1, 11, 1), stack
    )
    assert len(board.audit()["disconnected"]["N"]) == 2
    board.pads.clear()
    assert not board.audit()["disconnected"]


def test_unused_land_and_inner_path():
    stack = Stackup.read(source())
    pads = [
        Pad(
            ref,
            "1",
            "N",
            (layer,),
            (x, 0),
            Point(x, 0).buffer(0.3),
            Polygon(),
            Polygon(),
            False,
        )
        for ref, layer, x in [("A", 1, 0), ("B", 16, 10)]
    ]
    board = CopperBoard(
        pads,
        [Trace("N", 1, 0.2, (0, 0), (5, 0)), Trace("N", 16, 0.2, (5, 0), (10, 0))],
        [Via("N", (5, 0), 0.6, 0.25, unused=(15,))],
        [],
        box(-1, -1, 11, 1),
        stack,
    )
    path = trace_path(board, ("A", "1"), ("B", "1"))
    assert path["planar"] == pytest.approx(10)
    assert path["estimated"] == pytest.approx(10 + 22 * 0.0254)
    assert metal(board, "N", 15).is_empty
    assert not board.audit()["disconnected"]
