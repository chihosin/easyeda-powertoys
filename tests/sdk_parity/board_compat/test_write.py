import json
import shutil

import pytest
from easyeda_powertoys import EasyEDAPcb
from test_metadata import board, row, rule


def make(tmp_path):
    return board(
        tmp_path,
        row("META", "META", title="BOARD", description="old", vendor=12),
        rule("PASTE", 2, 2),
    )


def reopen(pcb, tmp_path):
    folder = tmp_path.parent / (tmp_path.name + "-result")
    shutil.copytree(tmp_path, folder)
    for name, data in pcb.design.updates().items():
        (folder / name).write_bytes(data)
    return EasyEDAPcb(folder / "board.eprj3")


def test_metadata_identity_isolation_and_lossless_updates(tmp_path):
    pcb = make(tmp_path)
    before = (tmp_path / "pcb.epcb2").read_bytes()
    assert not pcb.set_property_value("batch", "new")
    assert pcb.set_property_value("batch", "", create=True)
    obj = pcb.get_property_object("batch")
    assert obj.value == ""
    assert pcb.upsert_property("batch", "β") is obj
    assert obj.value == "β" and pcb.by_source(obj.source) is obj
    assert pcb.set_property_value("description", "new")
    assert pcb.design.updates()["pcb.epcb2"] == before.replace(b'"old"', b'"new"')
    other = pcb.design.fork().pcb
    assert other.remove_property("batch") and not other.remove_property("batch")
    assert other.set_property_value("description", "old")
    assert other.design.updates() == {} and other.design.diff() == []
    assert pcb.get_property("batch") == "β"
    with pytest.raises(PermissionError):
        pcb.save_copy(
            tmp_path / "bad",
            client=None,
            expected_digest=pcb.design.version,
            allow_board_properties={"description"},
        )
    with pytest.raises(ValueError):
        pcb.remove_property("title")
    with pytest.raises(TypeError):
        pcb.upsert_property("batch", False)
    reopened = reopen(pcb, tmp_path)
    assert reopened.get_property("batch") == "β"
    assert reopened.get_property("description") == "new"
    assert reopened.remove_property("batch")
    assert (tmp_path / "pcb.epcb2").read_bytes() == before
    assert EasyEDAPcb(tmp_path / "board.eprj3").get_property("batch") is None


def test_rename_updates_native_index_preserves_custom_json(tmp_path):
    make(tmp_path)
    path = tmp_path / "board.eprj3"
    data = json.loads(path.read_text())
    data["profile"]["pcbs"]["p"]["title"] = "BOARD"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(data, indent=3).encode() + b"\r\n")
    pcb = EasyEDAPcb(path)
    pcb.upsert_property("title", "alpha")
    assert pcb.design.updates()[path.name] == path.read_bytes().replace(
        b'"BOARD"', b'"alpha"'
    )
    assert reopen(pcb, tmp_path).get_property("title") == "alpha"
    with pytest.raises(ValueError):
        pcb.upsert_property("title", " ")


def test_legacy_board_metadata_roundtrip(tmp_path):
    make(tmp_path)
    path = tmp_path / "board.eprj3"
    data = json.loads(path.read_text())
    data["easyeda_monkey"] = {
        "boards": {"p": {"properties": {"batch": "old"}, "vendor": 17}}
    }
    path.write_text(json.dumps(data))
    pcb = EasyEDAPcb(path)
    assert pcb.get_property("batch") == "old"
    pcb.upsert_property("batch", "new")
    data["easyeda_monkey"]["boards"]["p"]["properties"]["batch"] = "new"
    assert json.loads(pcb.design.updates()[path.name]) == data
    assert reopen(pcb, tmp_path).get_property("batch") == "new"


def test_bad_extension_fails_closed(tmp_path):
    make(tmp_path)
    path = tmp_path / "board.eprj3"
    data = json.loads(path.read_text())
    data["easyeda_monkey"] = {
        "boards": {"p": {"properties": {"description": "ambiguous"}}}
    }
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        EasyEDAPcb(path).get_property("description")


def test_page_defaults_and_native_paste(tmp_path):
    pcb = make(tmp_path)
    assert pcb.paper == "A4" and pcb.title_block is None
    assert not pcb.legacy_teardrops and pcb.drill_symbol_profile is None
    assert pcb.pad_to_paste_clearance_ratio == 0
    assert pcb.pad_to_paste_clearance == pytest.approx(0.0508)
    pcb.paper = "A3"
    assert reopen(pcb, tmp_path).paper == "A3"


def test_artwork_and_drill_profile_roundtrip(tmp_path):
    from easyeda_powertoys.board_artwork import (
        Barcode,
        Constraint,
        ConstraintMember,
        DrillChart,
        DrillMap,
        DrillSymbolAssignment,
        DrillSymbolProfile,
        GeneratedObject,
        StackupTable,
        Table,
        TableCell,
    )
    from easyeda_powertoys.schematic_types import TitleBlock

    pcb = make(tmp_path)
    records = {
        "constraints": Constraint("horizontal", members=[ConstraintMember("a")]),
        "barcodes": Barcode(text="P11"),
        "tables": Table(cells=[TableCell("FAB")]),
        "drill_maps": DrillMap(offset_x=1.2),
        "drill_charts": DrillChart(row_shapes=[(1, 3)]),
        "stackup_tables": StackupTable(units="mm"),
        "generated_items": GeneratedObject(name="vias"),
    }
    pcb.title_block = TitleBlock(title="Test", comments={1: "RevB"})
    pcb.drill_symbol_profile = DrillSymbolProfile(
        assignments=[DrillSymbolAssignment("via", letter="B")]
    )
    for name, item in records.items():
        assert len(getattr(pcb, name)) == 0
        assert pcb.add_object(item) == item
        assert item in pcb.objects
    copy = reopen(pcb, tmp_path)
    assert copy.title_block == pcb.title_block
    assert copy.drill_symbol_profile == pcb.drill_symbol_profile
    for name, item in records.items():
        assert list(getattr(copy, name)) == [item]
        assert not copy.remove_object(item)
        item = getattr(copy, name)[0]
        assert copy.remove_object(item)
        assert not copy.remove_object(item)
        assert len(getattr(pcb, name)) == 1


def test_strict_artwork_codec():
    from easyeda_powertoys.board_artwork import (
        Barcode,
        Table,
        TableCell,
        encode,
        restore,
    )
    from easyeda_powertoys.pcb_graphics import Stroke

    item = Table(border_stroke=Stroke(0.2), cells=[TableCell("FAB")])
    assert restore(json.loads(json.dumps(encode(item))), Table) == item
    for bad in (
        {"height": True},
        {"width": float("nan")},
        {"margins": {"missing": 1}},
        {"text": None},
    ):
        with pytest.raises((ValueError, TypeError)):
            restore(bad, Barcode)


def test_board_new_and_bake_failure():
    pcb = EasyEDAPcb.new(paper="A2")
    assert pcb.paper == "A2" and len(pcb.copper_layers) == 2
    assert pcb.variants == []
    with pytest.raises(ValueError):
        pcb.bake_virtual_layers({"layers": ["UNKNOWN"]})


def test_native_title_must_match_even_when_live_document_omits_meta(tmp_path):
    from easyeda_powertoys.transaction import _check_properties

    pcb = make(tmp_path)
    result = {
        "pcb": "p",
        "source": row("DOCHEAD", "p", docType="PCB", uuid="p"),
        "pcbTitle": "BOARD",
    }
    actions = [{"type": "META", "id": "title", "value": "BOARD"}]
    _check_properties(result, pcb._document, actions)
    for title in ("wrong", None):
        result["pcbTitle"] = title
        with pytest.raises(ValueError):
            _check_properties(result, pcb._document, actions)
    result["pcbTitle"] = "BOARD"
    with pytest.raises(ValueError):
        _check_properties(
            result,
            pcb._document,
            [{"type": "META", "id": "description", "value": "bad"}],
        )


@pytest.mark.parametrize(
    "invalid", ["../evil", "a/b", r"a\b", "a:b", "\0", "\n", ".", ".."]
)
def test_title_must_be_a_single_safe_filename(tmp_path, invalid):
    pcb = make(tmp_path)
    with pytest.raises(ValueError):
        pcb.upsert_property("title", invalid)
    assert not pcb.design.updates()


def test_published_title_requires_the_native_member_filename(tmp_path):
    from easyeda_powertoys.transaction import publish_copy

    root = tmp_path / "source"
    root.mkdir()
    pcb = make(root)
    pcb.upsert_property("title", "Next")
    plan = pcb.design._compile()
    assert plan.rename_member == ("pcb.epcb2", "Next.epcb2")
    result = publish_copy(
        pcb.design.project_path,
        tmp_path / "out",
        pcb.design.version,
        pcb.design.updates(),
        EasyEDAPcb,
        rename_member=plan.rename_member,
    )
    assert (result.parent / "Next.epcb2").exists()
    assert not (result.parent / "pcb.epcb2").exists()
    assert EasyEDAPcb(result).get_property("title") == "Next"
    assert (root / "pcb.epcb2").exists()
    with pytest.raises(ValueError):
        publish_copy(
            pcb.design.project_path,
            tmp_path / "bad",
            pcb.design.version,
            pcb.design.updates(),
            EasyEDAPcb,
            rename_member=("pcb.epcb2", "../evil.epcb2"),
        )


def test_constructor_without_path_is_a_private_board(tmp_path):
    a, b = EasyEDAPcb(), EasyEDAPcb()
    assert a.paper == b.paper == "A4" and a.uuid != b.uuid
    assert a.design.pcb is a and a.project.pcb is a
    assert len(a.footprints) == len(b.segments) == 0
    a.upsert_property("revision", "draft")
    assert b.get_property("revision") is None
    assert a.design.fork().pcb.get_property("revision") == "draft"
    result = a.project.write_project(tmp_path / "result")
    assert EasyEDAPcb(result.project_file).get_property("revision") == "draft"
    with pytest.raises(ValueError):
        EasyEDAPcb(pcb="unbound")
    with pytest.raises((TypeError, ValueError)):
        EasyEDAPcb.from_file(None)


def test_authorized_board_settings_are_separate_from_user_keys(tmp_path):
    pcb = make(tmp_path)
    pcb.paper = "A3"
    with pytest.raises(PermissionError):
        pcb.save_copy(
            tmp_path / "blocked",
            client=None,
            expected_digest=pcb.design.version,
            allow_board_properties=["paper"],
        )
    assert not (tmp_path / "blocked").exists()
    with pytest.raises(ValueError):
        pcb.project.set_path("company", "example")
    with pytest.raises(ValueError):
        pcb.fabrication()


def test_equal_annotations_in_other_candidates_cannot_be_removed(tmp_path):
    from easyeda_powertoys.board_artwork import Barcode

    pcb = make(tmp_path)
    item = Barcode(text="A")
    assert pcb.add_object(item) is item
    assert pcb.barcodes[0] is item
    other = pcb.design.fork().pcb
    assert other.barcodes[0] is not item and not other.remove_object(item)
    item.text = "B"
    with pytest.raises(ValueError):
        pcb.design.updates()
    assert other.barcodes[0].text == "A"
    item.text = "A"
    assert pcb.remove_object(item)
    assert not pcb.design.updates()


def test_native_teardrop_does_not_infer_legacy_mode(tmp_path):
    pcb = board(tmp_path, row("TEARDROP", "drop", legacy=True))
    with pytest.raises(ValueError, match="TEARDROP"):
        _ = pcb.legacy_teardrops
    data = pcb.teardrops()
    assert data[0]["legacy"] is True
    data[0].clear()
    assert pcb.teardrops()[0]["legacy"] is True
