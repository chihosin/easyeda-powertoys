import json

import pytest
from easyeda_powertoys import EasyEDADesign, EasyEDAPcb, NetRef, Segment, Via


@pytest.fixture
def project(tmp_path):
    path = tmp_path / "a.eprj3"
    path.write_text(
        json.dumps(
            {
                "profile": {
                    "boards": {"b": {"uuid": "b", "title": "A"}},
                    "pcbs": {"p": {"uuid": "p", "board": "b"}},
                }
            }
        )
    )

    def row(kind, key, **body):
        return json.dumps({"type": kind, "id": key}) + "||" + json.dumps(body) + "|\n"

    (tmp_path / "board.epcb2").write_text(
        row("DOCHEAD", "head", docType="PCB", uuid="p")
        + row("NET", '["NET","GND"]')
        + row(
            "LINE",
            "line",
            netName="GND",
            layerId=1,
            width=10,
            startX=0,
            startY=100,
            endX=200,
            endY=100,
        )
        + row(
            "VIA",
            "via",
            netName="GND",
            centerX=200,
            centerY=100,
            viaDiameter=16,
            holeDiameter=8,
            viaType="NORMAL",
        )
        + row("POLY", "outline", layerId=11, width=0, path=[0, 0, "L", 100, 100])
        + row("FUTURE", "u", opaque=1)
    )
    return path


def test_board_live_objects_and_sources(project):
    d = EasyEDADesign.from_file(project)
    pcb = d.pcb
    assert isinstance(pcb, EasyEDAPcb)
    (s,) = pcb.segments
    assert pcb.objects.first(Segment) is pcb.by_source(s.source) is s
    assert list(pcb.iter_objects()) == pcb.objects.to_list()
    assert pcb.objects.count(Via) == 1
    assert s.start_y == pytest.approx(-2.54) and s.width == pytest.approx(0.254)
    assert pcb.resolve_net_name(s.net) == "GND"
    assert pcb.resolve_net_name(None) == ""
    assert pcb.net_table().name_of(NetRef(ordinal=1000)) == ""
    assert pcb.net_table().name_of(NetRef(name="unknown")) == "unknown"
    assert pcb.top_level_outline_items() == [pcb.gr_lines[0]]
    assert pcb.source_path == project.parent / "board.epcb2"
    assert EasyEDAPcb(pcb.source_path).uuid == EasyEDAPcb.from_file(project).uuid == "p"
    assert d.fork().pcb.segments[0] is not s
    with pytest.raises(ValueError):
        EasyEDAPcb(project).resolve_net_name(s.net)
    with pytest.raises(TypeError):
        pcb.segments.append(s)


def test_bad_layer_and_duplicate_net(project):
    file = project.parent / "board.epcb2"
    text = file.read_text()
    for bad in [
        text.replace('"layerId": 1,', '"layerId": 99,'),
        text + '{"type":"NET","id":"[\\"NET\\", \\"GND\\"]"}||{}|',
    ]:
        file.write_text(bad)
        with pytest.raises(ValueError):
            EasyEDAPcb(project).objects.to_list()
    file.write_text(text)
    assert EasyEDAPcb(project).segments[0].uuid == "line"


def test_strokes_preserve_width_and_isolation(project):
    with (project.parent / "board.epcb2").open("a") as f:
        f.write(
            '{"type":"POUR","id":"test"}||{"layerId":1,"path":[[0,0,"L",10,0,10,10,0,0]]}|\n'
        )
        f.write(
            '{"type":"POURED","id":"[\\"POURED\\",\\"test\\"]"}||{"pourFill":[{"fill":false,"strokeWidth":1,"path":[[0,0,"L",1,0]]}]}|'
        )
    board = EasyEDAPcb(project)
    (zone,) = board.zones
    assert zone.fill_state == "saved" and not zone.filled_polygons
    width, path = zone.fill_strokes[0]
    assert width == pytest.approx(0.254)
    assert path[-1].x == pytest.approx(0.254)
    assert board.by_source(zone.source) is zone


def test_table_owns_resolution_and_preserves_named_lookup(project):
    left = EasyEDAPcb(project)
    right = EasyEDAPcb(project)
    table = left.net_table()
    ref = table.resolve(NetRef(name="GND"))
    assert ref.ordinal is not None and ref.name == "GND"
    with pytest.raises(ValueError):
        right.net_table().name_of(ref)
    with pytest.raises(ValueError):
        right.net_table().name_of(left.segments[0].net.with_name("GND"))
    left.nets[0].name = "changed"
    assert table.name_of(NetRef(ordinal=ref.ordinal)) == "GND"
    assert left.net_table().name_of(NetRef(ordinal=ref.ordinal)) == "changed"
    assert table.resolve(NetRef(name="absent")).ordinal is None
    assert table.name_of(None) == ""


@pytest.mark.parametrize("name", ["footprints", "segments", "layers", "vias", "nets"])
def test_board_collections_cannot_be_shadowed(project, name):
    with EasyEDADesign.from_file(project) as design:
        pcb = design.pcb
        original = list(getattr(pcb, name))
        with pytest.raises(AttributeError, match=name):
            setattr(pcb, name, [])
        with pytest.raises(AttributeError):
            delattr(pcb, name)
        assert list(getattr(pcb, name)) == original
        assert not design.updates()
