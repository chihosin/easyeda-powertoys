import json
from hashlib import sha256

import pytest
from easyeda_powertoys import EasyEDAPcb


def row(kind, uid, **body):
    header = json.dumps({"type": kind, "id": uid})
    return f"{header}||{json.dumps(body)}|\n"


def board(tmp_path, *records):
    path = tmp_path / "board.eprj3"
    path.write_text(
        json.dumps(
            {
                "profile": {
                    "boards": {"b": {"uuid": "b", "title": "B"}},
                    "pcbs": {"p": {"uuid": "p", "board": "b"}},
                }
            }
        )
    )
    (tmp_path / "pcb.epcb2").write_text(
        row("DOCHEAD", "p", docType="PCB", uuid="p") + "".join(records)
    )
    return EasyEDAPcb(path)


def rule(kind, top, bottom, name="default"):
    return row(
        "RULE",
        json.dumps(["RULE", kind, name]),
        ruleState="DEFAULT",
        ruleContext={"unit": "mm", "padTopExpan": top, "padBotExpan": bottom},
    )


def test_native_defaults_are_distinct_from_pad_overrides(tmp_path):
    pcb = board(
        tmp_path,
        rule("SOLDER", 2, 2),
        rule("PASTE", 1, 1),
        row("PAD", "land", topPasteExpansion=7),
    )
    assert pcb.pad_to_mask_clearance == pytest.approx(0.0508)
    assert pcb.pad_to_paste_clearance == pytest.approx(0.0254)


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [rule("SOLDER", 1, 2)],
        [rule("SOLDER", 0, 0), rule("SOLDER", 1, 1, "other")],
        [rule("SOLDER", True, True)],
        [rule("SOLDER", None, None)],
        [rule("SOLDER", -1000, -1000)],
    ],
)
def test_no_unique_numeric_mask(tmp_path, rows):
    pcb = board(tmp_path, *rows, rule("PASTE", 0, 0))
    with pytest.raises(ValueError):
        _ = pcb.pad_to_mask_clearance
    assert pcb.pad_to_paste_clearance == 0


def test_only_authored_document_text_is_board_metadata(tmp_path):
    pcb = board(
        tmp_path,
        row("META", "META", title="PCB1", description="", board="b"),
        row("ATTR", "a", parentId="component", key="title", value="wrong"),
    )
    assert [(p.key, p.value) for p in pcb.iter_properties()] == [
        ("title", "PCB1"),
        ("description", ""),
    ]
    assert pcb.get_property("board") is None
    assert pcb.get_property_value("description", "fallback") == ""
    assert pcb.get_property_value("missing", "fallback") == "fallback"
    for prop in pcb.properties:
        assert pcb.get_property_object(prop.key) is prop
        assert (
            pcb.objects.first("BoardProperty", key=prop.key)
            is pcb.by_source(prop.source)
            is prop
        )


def test_native_groups_and_annotation_source_lookup(tmp_path):
    pcb = board(
        tmp_path,
        row("GROUP", "g", groupName="Front"),
        row(
            "IMAGE",
            "im",
            layerId=3,
            startX=10,
            startY=20,
            angle=30,
            mirror=True,
            locked=False,
            width=80,
            height=70,
            groupId="g",
        ),
        row(
            "DIMENSION",
            "dim",
            type="ANGLE",
            coords=[0, 1, 2, 3, 4, 5],
            layerId=3,
            groupId="g",
        ),
        row("ATTR", "a", parentId="part", key="ref", value="Q", groupID="g"),
    )
    assert pcb.groups[0].members == ("im", "dim", "a")
    assert pcb.groups[0].name == "Front"
    assert pcb.images[0].at_y == pytest.approx(-0.508)
    assert pcb.images[0].layer == "F.SilkS"
    assert pcb.images[0].mirror is True and pcb.images[0].locked is False
    assert pcb.dimensions[0].points[1] == pytest.approx((0.0508, -0.0762))
    for item in (pcb.groups[0], pcb.images[0], pcb.dimensions[0]):
        assert pcb.by_source(item.source) is pcb.objects.first(uuid=item.uuid) is item


def test_x_net_keeps_route_order_and_endpoint_ids(tmp_path):
    nodes = [
        {"net": "A", "padId": "J1a"},
        {"net": "A", "padId": None},
        {"net": "B", "padId": "J2b"},
    ]
    pcb = board(
        tmp_path,
        row(
            "X_NET",
            "x",
            name="line",
            xNet={"nodes": nodes, "start": nodes[0], "end": nodes[-1]},
        ),
    )
    (chain,) = pcb.net_chains
    assert chain.name == "line"
    assert chain.members == ("A", "B")
    assert chain.terminal_pads == ("J1a", "J2b")
    assert pcb.by_source(chain.source) is chain


def test_font_assets_must_be_attached_to_this_pcb(tmp_path):
    data = "data:font/ttf;base64,AAEAAA=="
    key = sha256(data.encode()).hexdigest()
    blob = row("DOCHEAD", "h", docType="BLOB", uuid="blobs") + row(
        "BLOB", key, content=data
    )
    outline = row("DOCHEAD", "f", docType="FONT", uuid="FONT") + row(
        "FONT", "glyph", path=[]
    )
    pcb = board(tmp_path, blob, outline)
    assert not pcb.embedded_fonts and not pcb.embedded_files
    pcb = board(
        tmp_path,
        row("OBJ", "o", path="blob:" + key, fileName="a.ttf"),
        row("OBJ", "s", path="data:text/plain,foo", fileName="b.txt"),
        blob,
    )
    assert pcb.embedded_fonts
    assert [f.name for f in pcb.embedded_files] == ["a.ttf", "b.txt"]
    assert pcb.embedded_files[0].content == data
    assert pcb.by_source(pcb.embedded_files[0].source) is pcb.embedded_files[0]


@pytest.mark.parametrize(
    "record,name",
    [
        (row("OBJ", "o", path="blob:missing", fileName="x"), "embedded_files"),
        (row("DIMENSION", "d", type="ANGLE", coords=[1], layerId=3), "dimensions"),
        (row("X_NET", "n", name="bad", xNet={}), "net_chains"),
    ],
)
def test_invalid_metadata_has_no_successful_projection(tmp_path, record, name):
    pcb = board(tmp_path, record)
    with pytest.raises(ValueError):
        list(getattr(pcb, name))


def test_documented_zero_string_is_ungrouped(tmp_path):
    pcb = board(
        tmp_path, row("GROUP", "g", groupName="A"), row("IMAGE", "i", groupId="0")
    )
    assert pcb.groups[0].members == ()


def test_group_membership_never_invents_an_owner(tmp_path):
    pcb = board(tmp_path, row("IMAGE", "i", groupId="orphan"))
    with pytest.raises(ValueError):
        list(pcb.groups)


def test_mismatched_chain_end_is_not_a_terminal(tmp_path):
    nodes = [{"net": "GND", "padId": "a"}, {"net": "GND", "padId": "b"}]
    pcb = board(
        tmp_path,
        row(
            "X_NET",
            "n",
            name="g",
            xNet={
                "nodes": nodes,
                "start": nodes[0],
                "end": {"padId": "c", "net": "GND"},
            },
        ),
    )
    with pytest.raises(ValueError):
        list(pcb.net_chains)


def test_board_rejects_incorrect_rule_identity(tmp_path):
    pcb = board(
        tmp_path,
        row(
            "RULE",
            '["OTHER","SOLDER","bad"]',
            ruleState="DEFAULT",
            ruleContext={"padTopExpan": 2, "padBotExpan": 2},
        ),
    )
    with pytest.raises(ValueError):
        _ = pcb.pad_to_mask_clearance


def test_attachment_rejects_blob_id_content_mismatch(tmp_path):
    key = "b" * 64
    pcb = board(
        tmp_path,
        row("OBJ", "o", path="blob:" + key, fileName="x"),
        row("DOCHEAD", "h", docType="BLOB", uuid="blobs"),
        row("BLOB", key, content="data:text/plain,x"),
    )
    with pytest.raises(ValueError):
        _ = pcb.embedded_fonts


def test_named_endpoints_cannot_disagree_with_the_node_net(tmp_path):
    start = {"padId": "a", "net": "A"}
    end = {"padId": "b", "net": "B"}
    pcb = board(
        tmp_path,
        row(
            "X_NET",
            "x",
            name="line",
            xNet={
                "nodes": [start, end],
                "start": {"padId": "a", "net": "C"},
                "end": end,
            },
        ),
    )
    with pytest.raises(ValueError):
        list(pcb.net_chains)


def test_batch_close_releases_owner_on_success_or_exception(tmp_path):
    from easyeda_powertoys import StaleDesignError

    pcb = board(tmp_path, row("META", "META", title="test"))
    source = pcb.design.project_path
    with pcb as selected:
        assert selected is pcb
        other = pcb.design.fork()
        prop = pcb.get_property_value("title")
    assert prop == "test" and other.pcb.project.pcb is other.pcb
    assert pcb.design.project is None
    with pytest.raises(StaleDesignError), pcb:
        pytest.fail("retired board")
    with pytest.raises(RuntimeError, match="stop"), EasyEDAPcb(source) as next_board:
        raise RuntimeError("stop")
    assert next_board.design.project is None
