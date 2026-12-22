"""SDK09 native conversion in mm, traced through the serialized document."""

from copy import deepcopy
from dataclasses import replace
from math import sqrt

import pytest
from easyeda_powertoys import Arc, Keepout, NetRef, Segment, Via, Zone, ZonePolygon
from easyeda_powertoys.design import Design, path_points, records
from easyeda_powertoys.native import encode_documents, parse_documents
from easyeda_powertoys.pcb_graphics import arc_midpoint
from easyeda_powertoys.pcb_objects import append_primitive

NET = NetRef(name="N")
LINE = Segment(2.54, 5.08, 7.62, -2.54, 0.254, "F.Cu", NET)
VIA = Via(7.62, -2.54, 0.762, 0.3048, ["F.Cu", "B.Cu"], net=NET)
POLY = ZonePolygon([(0.0, 0.0), (12.0, 0.0), (12.0, 6.0), (0.0, 6.0)])
POUR = Zone(
    net=NET,
    layers=["B.Cu"],
    name="Plane",
    priority=3,
    min_thickness=0.2032,
    polygons=[POLY],
)
REGION = Zone(
    layers=["F.Cu"],
    keepout=Keepout(pads="allowed", footprints="allowed"),
    polygons=[POLY],
)


@pytest.fixture
def design():
    return Design(
        {
            "p": [
                ({"type": "DOCHEAD"}, {"docType": "PCB", "uuid": "p"}),
                (
                    {"type": "PAD_NET", "id": '["PAD_NET","r","1","p1"]'},
                    {"padNet": "N"},
                ),
                ({"type": "POUR", "id": "saved"}, {"netName": "N", "layerId": 1}),
                ({"type": "POURED", "id": '["POURED","saved"]'}, {"pourFill": []}),
            ]
        }
    )


def append(design, obj, net="N"):
    return append_primitive(
        design,
        obj,
        net=net,
        layer_id={"F.Cu": 1, "B.Cu": 2, "In1.Cu": 15, "F.SilkS": 3}.__getitem__,
    )


def reopen(design):
    return Design(parse_documents(encode_documents(design.docs)))


def test_segment_via_and_source_membership(design):
    start = append(design, LINE)
    hole = append(design, VIA)
    assert design.needs_repour and not records(design.doc, "POURED")
    assert design.authorized == {("LINE", start), ("VIA", hole)}
    doc = reopen(design).doc
    ((header, line),) = records(doc, "LINE")
    assert (header["id"], line["layerId"], line["netName"]) == (start, 1, "N")
    assert [
        line[k] for k in ("startX", "startY", "endX", "endY", "width")
    ] == pytest.approx([100, -200, 300, 100, 10])
    ((header, via),) = records(doc, "VIA")
    assert (header["id"], via["viaType"], via["netName"]) == (hole, "NORMAL", "N")
    assert [
        via[k] for k in ("centerX", "centerY", "viaDiameter", "holeDiameter")
    ] == pytest.approx([300, 100, 30, 12])


@pytest.mark.parametrize("angle", [90, -90, 180, -180, 270, -270, 79.125])
def test_arc_sweep_and_roundtrip(design, angle):
    start = (2.54, 5.08)
    end = (7.62, -2.54)
    mid = arc_midpoint(start, end, angle)
    uid = append(design, Arc(*start, *mid, *end, 0.254, "B.Cu", NET))
    ((header, row),) = records(reopen(design).doc, "ARC")
    assert (header["id"], row["netName"], row["layerId"], row["arcType"]) == (
        uid,
        "N",
        2,
        "DOT",
    )
    assert [
        row[k] for k in ("startX", "startY", "endX", "endY", "width", "angle")
    ] == pytest.approx([100, -200, 300, 100, 10, angle], abs=1e-12)


def test_arc_through_point_need_not_bisect_the_sweep(design):
    append(design, Arc(1, 0, 0.5, sqrt(3) / 2, -1, 0, 0.2, "B.Cu", NET))
    ((_, row),) = records(reopen(design).doc, "ARC")
    assert row["angle"] == pytest.approx(-180)


def test_solid_boundary_and_keepout(design):
    uid = append(design, POUR)
    rule = append(design, REGION, "")
    doc = reopen(design).doc
    header, pour = records(doc, "POUR")[-1]
    assert (
        header["id"],
        pour["netName"],
        pour["layerId"],
        pour["name"],
        pour["order"],
    ) == (uid, "N", 2, "Plane", 3)
    assert pour["pourType"] == {"pourType": "SOLID", "fineness": pytest.approx(8)}
    ((header, keep),) = records(doc, "REGION")
    assert (header["id"], keep["regionType"], keep["layerId"]) == (rule, "PROHIBIT", 1)
    assert "netName" not in keep and set(keep["prohibitType"]) == {
        "TRACK",
        "VIA",
        "COPPER",
    }
    for row in [keep, pour]:
        (loop,) = row["path"]
        vertices = path_points(loop)
        assert len(vertices) == 5
        for a, b in zip(vertices, [*POLY.points, POLY.points[0]], strict=True):
            assert a == pytest.approx(b)


@pytest.mark.parametrize(
    "obj,net",
    [
        (LINE, ""),
        (LINE, "unknown"),
        (replace(LINE, layer="F.SilkS"), "N"),
        (replace(LINE, width=0), "N"),
        (replace(LINE, locked=True), "N"),
        (replace(LINE, custom_properties={"x": "y"}), "N"),
        (replace(LINE, uuid="user"), "N"),
        (Arc(0, 0, 1, 0, 2, 0, 0.1, "F.Cu", NET), "N"),
        (Arc(0, 0, 0, 0, 0, 1, 0.1, "F.Cu", NET), "N"),
        (Arc(0, 0, float("nan"), 2, 1, 1, 0.1, "F.Cu", NET), "N"),
        (replace(VIA, drill=-0.1), "N"),
        (replace(VIA, drill=0.762), "N"),
        (replace(VIA, via_type="blind"), "N"),
        (replace(VIA, layers=["F.Cu", "In1.Cu"]), "N"),
        (replace(VIA, layers=["B.Cu", "F.Cu"]), "N"),
        (replace(VIA, remove_unused_layers=True), "N"),
        (replace(VIA, filling=False), "N"),
        (replace(VIA, free=True), "N"),
        (POUR, ""),
        (replace(POUR, layers=["F.Cu", "B.Cu"]), "N"),
        (replace(POUR, polygons=[POLY, POLY]), "N"),
        (replace(POUR, polygons=[ZonePolygon([(0, 0), (1, 1), (0, 1), (1, 0)])]), "N"),
        (replace(POUR, polygons=[replace(POLY, pts_segments=[["arc"]])]), "N"),
        (replace(POUR, thermal_gap=0.6), "N"),
        (replace(POUR, fill_enabled=True), "N"),
        (replace(POUR, fill_mode="hatch"), "N"),
        (replace(POUR, priority=-1), "N"),
        (replace(POUR, name=123), "N"),
        (REGION, "N"),
        (replace(REGION, net=NetRef(ordinal=999999)), ""),
        (replace(REGION, net=NetRef(name="unknown")), ""),
        (replace(REGION, keepout=Keepout()), ""),
        (replace(REGION, keepout=Keepout(tracks="invalid", pads="allowed")), ""),
    ],
)
def test_reject_before_edit_and_recover(design, obj, net):
    before = deepcopy(design.docs)
    with pytest.raises(ValueError):
        append(design, obj, net)
    assert design.docs == before and not design.authorized and not design.needs_repour
    assert append(design, LINE) == "em1"
