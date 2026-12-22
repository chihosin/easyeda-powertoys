import math
from xml.etree import ElementTree

import pytest
from easyeda_powertoys import Project
from easyeda_powertoys.drawing import draw_page, draw_symbol
from easyeda_powertoys.eprj3 import Document, Stream
from easyeda_powertoys.schematic import Schematic
from test_schematic import FIRST, SECOND, doc, fixture, line


def test_reused_page_layout_identity(tmp_path):
    schematic = Schematic(Project.read(fixture(tmp_path)))
    first, second = [draw_page(schematic.pages[k]) for k in (FIRST, SECOND)]
    assert first.layout["instance"] == FIRST
    assert second.layout["instance"] == SECOND
    assert first.layout["document"] == second.layout["document"] == "child"
    assert [p["point"] for p in first.layout["pins"] if p["owner"] == "r"] == [
        [20, 0],
        [30, 0],
        [40, 0],
    ]
    assert all(t["source"]["path"] == "child.esch2" for t in first.layout["components"])


def test_mirrored_rotated_terminal_agrees_with_compilation(tmp_path):
    project = Project.read(fixture(tmp_path))
    page = Schematic(project).pages[FIRST]
    page.components["r"].record.body.update(rotation=90, isMirror=True)
    drawing = draw_page(page)
    pin = next(
        p
        for p in drawing.layout["pins"]
        if p["owner"] == "r" and p["source"]["id"] == "p2"
    )
    assert math.dist(pin["point"], (20.0, 10.0)) < 1e-8
    expected = next(
        p
        for g in Schematic(project).graph()["groups"]
        for p in g["pins"]
        if p["instance"] == FIRST and p["pin"] == "2"
    )
    assert expected["point"] == [20.0, -10.0]


def test_symbol_three_point_arc_text_escaping_and_unknown_geometry():
    raw = (
        doc("SYMBOL", "s")
        + line("PART", "a")
        + line(
            "TEXT",
            "t",
            value="<A & B>",
            rotation=90,
            x=0,
            y=5,
            fontSize=5,
            yAxisDirection="up",
        )
        + line(
            "ARC",
            "a1",
            startX=-5,
            startY=0,
            referX=0,
            referY=5,
            endX=5,
            endY=0,
            yAxisDirection="up",
        )
        + line("NEW_SHAPE", "f")
    )
    symbol = Document(Stream.parse(raw.encode()).active["s"])
    result = draw_symbol(symbol, "a")
    assert "A 5 5 0 0 1 5 0" in result.svg
    assert ElementTree.fromstring(result.svg).find("{*}text").text == "<A & B>"
    assert result.layout["diagnostics"] == ["s: unsupported NEW_SHAPE"]
    with pytest.raises(ValueError):
        draw_symbol(symbol, "missing")
    symbol.of("ARC")[0].body["referY"] = 0
    with pytest.raises(ValueError, match="Collinear"):
        draw_symbol(symbol, "a")


def test_drawing_frame_table_occurrence_and_signed_ellipse(tmp_path):
    page = Schematic(Project.read(fixture(tmp_path))).pages[FIRST]
    component = page.components["r"]

    def cell(col):
        return {
            "rowIndex": 0,
            "columnIndex": col,
            "rowSpan": 1,
            "colSpan": 2 - col,
            "value": "={Designator}" if col == 0 else "covered",
        }

    raw = (
        doc("SYMBOL", "frame")
        + line(
            "TABLE",
            "row",
            startX=1,
            startY=2,
            rowSizes=[10],
            colSizes=[15, 15],
            tableCell=[cell(1), cell(0)],
            yAxisDirection="up",
        )
        + line(
            "ELLIPSE",
            "ellipse",
            centerX=11,
            centerY=2,
            radiusX=1,
            radiusY=-3,
            rotation=90,
        )
    )
    draft = Document(Stream.parse(raw.encode()).active["frame"])
    component.symbol = draft
    drawing = draw_page(page)
    assert [
        t["text"] for t in drawing.layout["texts"] if t["source"]["type"] == "TABLE"
    ] == [component.ref]
    ellipse = ElementTree.fromstring(drawing.svg).find("{*}ellipse")
    assert ellipse.get("rx") == "1" and ellipse.get("ry") == "3"
    draft.of("TABLE")[0].body["tableCell"][1]["colSpan"] = 3
    with pytest.raises(ValueError, match="span"):
        draw_page(page)


def test_sanitized_blob_static_vectors(tmp_path):
    import base64

    project = Project.read(fixture(tmp_path))
    body = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 4"><style>.ink{fill:#ff0022;}</style><path class="ink" d="M0 1L 2 3"/>{}</svg>'

    def encode(extra):
        return (
            "data:image/svg+xml;base64,"
            + base64.b64encode(
                body.replace("{}</svg>", extra + "</svg>").encode()
            ).decode()
        )

    raw = doc("BLOB", "BLOB") + line("BLOB", "x", content=encode(""))
    blob = Document(Stream.parse(raw.encode()).active["BLOB"])
    project.documents["BLOB"] = [blob]
    raw = (
        doc("SYMBOL", "s")
        + line("PART", "unit")
        + line("OBJ", "logo", startX=1, startY=2, width=10, height=4, content="blob:x")
    )
    symbol = Document(Stream.parse(raw.encode()).active["s"])
    result = draw_symbol(symbol, "unit", project=project)
    assert 'fill="#ff0022"' in result.svg and "data:" not in result.svg
    for unsafe in [
        "<script/>",
        '<image href="x"/>',
        '<path onclick="x" d="M1 2"/>',
        '<path d="M1 2" fill="url(x)"/>',
    ]:
        blob.of("BLOB")[0].body["content"] = encode(unsafe)
        result = draw_symbol(symbol, "unit", project=project)
        assert "s: unsupported OBJ" in result.layout["diagnostics"]
        assert unsafe not in result.svg
