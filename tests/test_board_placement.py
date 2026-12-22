import pytest
from easyeda_powertoys import EasyEDADesign
from test_pcb import board


def sample(path):
    return EasyEDADesign.from_file(board(path / "seed").manifest)


def test_move_scope_and_recovery(tmp_path):
    d = sample(tmp_path)
    b = d.pcb
    for allowed, fixed in [([], []), (["U1"], ["U1"])]:
        b.authorize(nets=[], movable=allowed, fixed=fixed)
        with pytest.raises(ValueError):
            b.rotate("U1", 45)
        assert not d.updates()
    b.authorize(nets=["D+"], movable=["U1"])
    pin = b.footprints[0].pads[0]
    old = pin.center
    b.rotate("U1", -180)
    assert b.footprints[0].at_angle == 270
    assert pin.center != old
    before = d.updates()
    with pytest.raises(ValueError):
        b.trace("D+", "B.Cu", 0.1, [pin.center, (40, 50), (40, 50)])
    assert d.updates() == before and not b.segments
    (edge,) = b.trace("D+", "B.Cu", 0.1, [pin.center, (40, 50)])
    with pytest.raises(ValueError, match="incident"):
        b.relocate("U1", (1, 2, 3))
    assert b.remove_object(edge)
    assert b.footprints[0].at_angle == 270 and d.updates()
    assert any(a["type"] == "COMPONENT" for a in b.preview()["actions"])
    b.discard_geometry()
    assert pin.center == old and not d.updates()


def test_precise_flip_and_lock(tmp_path):
    d = sample(tmp_path)
    b = d.pcb
    b.authorize(nets=[], movable=["U1"])
    b.flip("U1")
    assert b.footprints[0].layer == "F.Cu"
    b.flip("U1")
    assert not d.preview()["actions"]
    path = tmp_path / "seed" / "b.epcb2"
    path.write_bytes(
        path.read_bytes().replace(
            b'"valueVisible":true,"keyVisible":false,"locked":false',
            b'"valueVisible":true,"keyVisible":false,"locked":true',
        )
    )
    other = EasyEDADesign.from_file(d.project_path)
    other.pcb.authorize(nets=[], movable=["U1"])
    with pytest.raises(ValueError, match="Locked"):
        other.pcb.rotate("U1", 10)
    assert not other.updates()


def test_silk_explicit_scope_and_reset(tmp_path):
    from test_pcb import row

    p = board(
        tmp_path / "seed",
        row(
            "STRING",
            "badge",
            layerId=4,
            text="FoBE",
            x=0,
            y=0,
            angle=90,
            mirror=True,
            locked=False,
            fontFamily="default",
            bold=False,
        ),
    )
    d = EasyEDADesign.from_file(p.manifest)
    b = d.pcb
    label = b.gr_texts[0]
    with pytest.raises(ValueError):
        b.silkscreen("badge", (2, 3))
    b.authorize(nets=[], primitives=["badge", "oDesignator"])
    with pytest.raises(ValueError):
        b.silkscreen("oDesignator", (2, 3))
    b.silkscreen("badge", font_family="JetBrains Mono", bold=True)
    assert label.bold and label.font_family == "JetBrains Mono"
    assert label.is_mirrored and label.at_x == label.at_y == 0 and label.at_angle == 90
    b.silkscreen("badge", (3, 4), angle=-90)
    assert (label.at_x, label.at_y, label.at_angle) == pytest.approx((3, 4, 270))
    assert len(d.preview()["actions"]) == 1
    b.discard_geometry()
    assert not d.updates() and b.gr_texts[0].at_x == 0 and not b.gr_texts[0].bold
    b.authorize(nets=[], primitives=["oDesignator"], movable=["U1"])
    prop = b.footprints[0].get_property_object("Reference")
    before = prop.at_x
    b.silkscreen("oDesignator", (3, 4))
    assert prop.at_x != before
    b.discard_geometry()
    assert prop.at_x == before


def test_branch_source_aliases_and_interleaved_reset(tmp_path):
    d = sample(tmp_path)
    b = d.pcb
    b.authorize(nets=["D+"], movable=["U1"])
    old = b.pad("U1", "A", local_id="p1").center
    one, two = d.fork(), d.fork()
    one.pcb.rotate("U1", 90)
    assert one.pcb.pad("U1", "A", local_id="p1").center != old
    assert (
        b.pad("U1", "A", local_id="p1").center
        == two.pcb.pad("U1", "A", local_id="p1").center
        == old
    )
    for obj in (one, two, d):
        pr = obj.project.source
        stream = pr.streams["b.epcb2"]
        for doc in (pr.board().pcb, pr.documents["F"][0]):
            assert stream.active[doc.uuid] is doc.atoms
            first = doc.atoms[0]
            assert first is stream.atoms[first.line - 1]
    one.project.source.documents["F"][0].of("PAD")[0].body["hole"]["width"] = 123
    assert two.project.source.documents["F"][0].of("PAD")[0].body["hole"]["width"] == 4
    assert d.project.source.documents["F"][0].of("PAD")[0].body["hole"]["width"] == 4
    two.pcb.rotate("U1", 180)
    saved = two.updates()
    third = two.fork()
    two.pcb.discard_geometry()
    assert saved == third.updates() and not two.updates() and not d.updates()


def test_branch_preserves_history_and_ignores_mutation_of_saved_views(tmp_path):
    from test_pcb import row

    project = board(
        tmp_path / "seed",
        row("FUTURE", "gone", payload="temporary"),
        '{"type":"FUTURE","id":"gone"}|||\r\n',
    )
    root = EasyEDADesign.from_file(project.manifest)
    root.project.source.board().pcb.of("COMPONENT")[0].body["angle"] = 45
    for branch in (root.fork(), root.fork().fork()):
        stream = branch.project.source.streams["b.epcb2"]
        assert stream.encode() == (project.manifest.parent / "b.epcb2").read_bytes()
        assert [a.body for a in stream.atoms if a.key[2] == "gone"] == [
            {"payload": "temporary"},
            None,
        ]
        assert not any(a.key[2] == "gone" for a in stream.active["P"])
        assert branch.pcb.footprints[0].at_angle == 90
        branch.pcb.authorize(nets=[], movable=["U1"])
        branch.pcb.rotate("U1", 90)
        assert b"temporary" in branch.updates()["b.epcb2"]


def test_native_silk_weight_uses_numeric_bit(tmp_path):
    from easyeda_powertoys.eprj3 import Stream
    from test_pcb import row

    p = board(
        tmp_path / "seed",
        row(
            "STRING",
            "mark",
            text="IO",
            layerId=4,
            locked=False,
            x=11,
            y=21,
            bold=False,
            mirror=True,
        ),
    )
    d = EasyEDADesign.from_file(p.manifest)
    b = d.pcb
    b.authorize(nets=[], primitives=["mark"])
    b.silkscreen("mark", font_family="JetBrains Mono", bold=True)
    saved = Stream.parse(d.updates()["b.epcb2"])
    label = next(a.body for a in saved.active["P"] if a.key[2] == "mark")
    assert type(label["bold"]) is int and label["bold"] == 1
    assert label["mirror"] and label["x"] == 11 and label["y"] == 21


def test_font_records_require_scope_and_rollback(tmp_path):
    from easyeda_powertoys.eprj3 import Stream, compact
    from easyeda_powertoys.fab import typeface
    from test_pcb import row

    p = board(
        tmp_path / "seed",
        *[
            row(
                "STRING",
                uid,
                layerId=4,
                text="Foo",
                x=3,
                y=4,
                angle=90,
                mirror=True,
                locked=uid == "other",
                fontFamily="default",
                fontSize=25,
                bold=0,
            )
            for uid in ("badge", "other")
        ],
    )
    d = EasyEDADesign.from_file(p.manifest)
    b = d.pcb
    with pytest.raises(ValueError, match="Unauthorized"):
        b.embed_typeface("missing", primitive_ids=["badge"])
    b.authorize(nets=[], primitives=["badge", "other"])
    with pytest.raises(ValueError, match="locked"):
        b.embed_typeface("missing", primitive_ids=["badge", "other"])
    assert not d.updates()
    key = compact(["Foo", "Mono Bold", 2.5, 10, 0, 0, 0, 0])
    body = {"width": 30, "height": 25, "path": [[0, 0, "L", 2, 0, 2, 2, 0, 0]]}
    with pytest.MonkeyPatch.context() as m:
        m.setattr(typeface, "text_cache", lambda *args: (key, body))
        b.embed_typeface("mono.ttf", primitive_ids=["badge"])
    actions = d.preview()["actions"]
    assert {a["type"] for a in actions} == {"STRING", "FONT"}
    (raw,) = d.updates().values()
    assert Stream.parse(raw).active["FONT"][1].body == body
    a = next(a for a in actions if a["type"] == "STRING")
    assert a["value"] == a["expected"] | {"fontFamily": "Mono Bold"}
    with pytest.raises(PermissionError, match="FONT"):
        d.save_copy(
            tmp_path / "bad",
            client=None,
            expected_digest=d.version,
            allow_primitives=[("STRING", "badge")],
        )
    with pytest.raises(ValueError):
        b.silkscreen("badge", height=1)
    assert not (tmp_path / "bad").exists()
    b.discard_geometry()
    assert not d.updates()
