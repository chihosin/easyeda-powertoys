"""Byte-level edits and publication guards for closed native project copies."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from easyeda_powertoys import Client, EasyEDAError, Project
from easyeda_powertoys._desktop import Desktop
from easyeda_powertoys.transaction import patch, publish_copy

MANIFEST = (
    b'\xef\xbb\xbf{\r\n  "name" : "seed", "number":1.2300e+01, "profile":{'
    b'"boards":{"b":{"uuid":"b","title":"B"}},'
    b'"pcbs":{"p":{"uuid":"p","board":"b"}}}}\r\n'
)
PCB = (
    '\ufeff{"type":"DOCHEAD"}||{"docType":"PCB","uuid":"p"}|\r\n'
    '{"type":"X","id":"gone"}||{"retLine":true}|\r\n'
    '{"type":"X","id":"gone"}||\r\n'
    '  {"comment":"⚡||☀", "type":"NET", "id":"[\\"NET\\",\\"N||1\\"]"}||  '
    '{ "future" : [{"retLine":true}, "||", "\\u1234", -0.000e+00],'
    ' "ret\\u004cine" :\ttrue , "extra":42.0 }|  '
).encode()


@pytest.fixture
def seed(tmp_path):
    root = tmp_path / "seed"
    (root / "pcb").mkdir(parents=True)
    manifest = root / "seed.eprj3"
    manifest.write_bytes(MANIFEST)
    (root / "pcb/a.epcb2").write_bytes(PCB)
    (root / "data").write_bytes(b"opaque")
    return manifest


def toggle(p, old=True):
    edit = p.edit(expected_digest=p.digest)
    edit.set(p.board().pcb.net("N||1"), "retLine", expected=old, value=not old)
    return edit


@pytest.mark.parametrize(
    "report,code",
    [
        ({"ok": False, "summary": {"error": 0}}, "INVALID_SOURCE"),
        ({"ok": True, "summary": {"error": 1}}, "INVALID_SOURCE"),
        ({"ok": True, "summary": {}}, "INVALID_RESPONSE"),
    ],
)
def test_format_error_in_unchanged_stream_blocks_copy(
    seed, tmp_path, monkeypatch, report, code
):
    (seed.parent / "side.ecfg").write_bytes(b'{"type":"DOCHEAD"}||{"uuid":"u"}|')
    original = Project.read(seed)
    seen = []

    def run(self, *args, **kwargs):
        if args == ("--help",):
            return subprocess.CompletedProcess(args, 0, "JLCEDA Pro 4.1.128", "")
        assert args[:3] == ("format", "validate", "--file")
        path = Path(args[3])
        seen.append(path.name)
        value = (
            report
            if path.name == "side.ecfg"
            else {"ok": True, "summary": {"error": 0, "warning": 1}}
        )
        return subprocess.CompletedProcess(
            args, 0, json.dumps({"ok": True, "value": value}), ""
        )

    monkeypatch.setattr(Desktop, "_run", run)
    dest = tmp_path / "new"
    with pytest.raises(EasyEDAError) as failure:
        toggle(original).write_copy(dest, client=Client(sys.executable))
    assert failure.value.code == code
    assert failure.value.diagnostics["result"] == report
    assert Path(failure.value.diagnostics["path"]).name == "side.ecfg"
    assert seen == ["a.epcb2", "side.ecfg"]
    assert not dest.exists() and Project.read(seed).files == original.files


def test_single_token_forward_reverse_and_no_op(seed, tmp_path, monkeypatch):
    monkeypatch.setattr("easyeda_powertoys.native.validate_source", lambda *_: None)
    p = Project.read(seed)
    net = p.board().pcb.net("N||1")
    empty = p.edit(expected_digest=p.digest)
    empty.set(net, "retLine", expected=True, value=True)
    assert empty.updates() == {}
    assert empty.preview() == {"baseline": p.digest, "actions": []}
    stream = p.streams["pcb/a.epcb2"]
    assert patch(stream, stream.documents()) == PCB
    copy = empty.write_copy(tmp_path / "same", client=None)
    assert Project.read(copy).files == p.files

    edit = toggle(p)
    preview = edit.preview()
    assert preview == {
        "baseline": p.digest,
        "actions": [
            dict(**net.location(), field="retLine", expected=True, value=False)
        ],
    }
    preview["actions"][0]["value"] = True
    expected = PCB.replace(b":\ttrue ", b":\tfalse ")
    assert edit.updates() == {"pcb/a.epcb2": expected}
    changed = edit.write_copy(tmp_path / "forward", client=None)
    assert changed.read_bytes() == MANIFEST
    assert (changed.parent / "pcb/a.epcb2").read_bytes() == expected
    assert (changed.parent / "data").read_bytes() == b"opaque"
    back = toggle(Project.read(changed), False).write_copy(
        tmp_path / "back", client=None
    )
    assert Project.read(back).files == Project.read(seed).files == p.files


def test_wrong_target_stale_type_and_duplicate(seed):
    p = Project.read(seed)
    net = p.board().pcb.net("N||1")
    same_address = Project.read(seed).board().pcb.net("N||1")
    edit = p.edit(expected_digest=p.digest)
    for record, expected, value in [
        (same_address, True, False),
        (net, 1, False),
        (net, True, 0),
        (net, False, True),
    ]:
        with pytest.raises(ValueError):
            edit.set(record, "retLine", expected=expected, value=value)
    edit.set(net, "retLine", expected=True, value=False)
    with pytest.raises(ValueError):
        edit.set(net, "retLine", expected=True, value=False)
    net.body["retLine"] = False
    forged = toggle(p, False)
    with pytest.raises(ValueError):
        forged.updates()
    (seed.parent / "data").write_bytes(b"changed")
    with pytest.raises(ValueError):
        edit.updates()


@pytest.mark.parametrize("separator", [b",", b", "])
def test_ambiguous_net_rejected_even_with_different_id_spelling(seed, separator):
    path = seed.parent / "pcb/a.epcb2"
    row = PCB.splitlines()[-1].replace(b'\\",\\"', b'\\"' + separator + b'\\"')
    path.write_bytes(PCB + b"\n" + row)
    project = Project.read(seed)
    with pytest.raises(ValueError):
        project.edit(expected_digest=project.digest).set(
            project.board().pcb.of("NET")[0], "retLine", expected=True, value=False
        )


@pytest.mark.parametrize(
    "target", ["../outside.eprj3", r"..\outside.eprj3", "pcb/a.epcb2", ""]
)
def test_manifest_cannot_escape_or_collide(seed, tmp_path, target):
    p = Project.read(seed)
    dest = tmp_path / "copy"
    for name in (target, str(tmp_path / "outside.eprj3")):
        with pytest.raises(ValueError):
            publish_copy(seed, dest, p.digest, {}, lambda _: None, rename=name)
    assert list(tmp_path.iterdir()) == [seed.parent]


@pytest.mark.parametrize(
    "name", ["../data", "pcb/../data", "./data", r"pcb\a.epcb2", "missing"]
)
def test_update_must_be_exact_inventory_member(seed, tmp_path, name):
    p = Project.read(seed)
    with pytest.raises(ValueError):
        publish_copy(seed, tmp_path / "copy", p.digest, {name: b"x"}, lambda _: None)
    assert list(tmp_path.iterdir()) == [seed.parent]
    assert Project.read(seed).files == p.files


@pytest.mark.parametrize(
    "link", ["symlink", "hardlink", "parent", "inside", "traversal"]
)
def test_unsafe_copy_paths(seed, tmp_path, link):
    p = Project.read(seed)
    dest = tmp_path / "copy"
    if link == "symlink":
        (seed.parent / "alias").symlink_to(seed)
    elif link == "hardlink":
        (tmp_path / "alias").hardlink_to(seed)
    elif link == "parent":
        (tmp_path / "alias").symlink_to(tmp_path, target_is_directory=True)
        dest = tmp_path / "alias/copy"
    elif link == "inside":
        dest = seed.parent / "copy"
    else:
        dest = seed.parent / "../copy"
    with pytest.raises(ValueError):
        publish_copy(seed, dest, p.digest, {}, lambda _: None)
    assert not dest.exists()


@pytest.mark.parametrize("fault", ["source", "stage", "extra", "link", "empty_dir"])
def test_validation_must_leave_both_trees_unchanged(seed, tmp_path, fault):
    digest = Project.read(seed).digest

    def validate(manifest):
        if fault == "source":
            seed.write_bytes(b"changed")
        elif fault == "stage":
            manifest.write_bytes(b"changed")
        elif fault == "extra":
            (manifest.parent / "cache").touch()
        elif fault == "link":
            manifest.unlink()
            manifest.symlink_to(seed)
        else:
            (manifest.parent / "cache").mkdir()

    with pytest.raises(ValueError):
        publish_copy(seed, tmp_path / "copy", digest, {}, validate)
    assert list(tmp_path.iterdir()) == [seed.parent]


@pytest.fixture
def board(seed, monkeypatch):
    pytest.importorskip("shapely")
    from easyeda_powertoys.design import Design
    from easyeda_powertoys.native import encode_documents

    monkeypatch.setattr("easyeda_powertoys.native.validate_source", lambda *_: None)
    pcb = [({"type": "DOCHEAD"}, {"uuid": "p", "docType": "PCB"})]
    for name in ("R1", "R2"):
        part = {"x": 0, "y": 0, "angle": 0, "layerId": 1, "locked": False}
        pcb.append(({"type": "COMPONENT", "id": name}, part))
        pad_id = json.dumps(["PAD_NET", name, "1", "pad"])
        pcb.append(({"type": "PAD_NET", "id": pad_id}, {"padNet": ""}))
        for key, value in (("Footprint", "f"), ("Designator", name)):
            row = {
                "parentId": name,
                "key": key,
                "value": value,
                "keyVisible": False,
                "valueVisible": key == "Designator",
                "layerId": 3,
                "x": 0,
                "y": 0,
                "angle": 0,
                "locked": False,
                "mirror": False,
            }
            pcb.append(({"type": "ATTR", "id": name + key}, row))
    pcb.append(
        ({"type": "POLY", "id": "stroke"}, {"layerId": 3, "locked": False, "width": 1})
    )
    pcb.append(
        (
            {"type": "STRING", "id": "label"},
            {"layerId": 3, "locked": False, "x": 1, "y": 2},
        )
    )
    lib = [
        ({"type": "DOCHEAD"}, {"uuid": "f", "docType": "FOOTPRINT"}),
        (
            {"type": "PAD", "id": "pad"},
            {
                "num": "1",
                "layerId": 1,
                "centerX": 0,
                "centerY": 0,
                "padAngle": 0,
                "specialPad": [],
                "hole": None,
                "plated": False,
                "topSolderExpansion": 0,
                "bottomSolderExpansion": 0,
                "defaultPad": {"padType": "RECT", "width": 10, "height": 5},
            },
        ),
    ]
    docs = {"p": pcb, "f": lib}
    (seed.parent / "pcb/a.epcb2").write_text(encode_documents(docs))
    return Design(docs)


def test_candidate_digest_and_all_footprint_users(seed, tmp_path, board):
    from easyeda_powertoys.candidate import save_candidate

    digest = Project.read(seed).digest
    dest = tmp_path / "new"
    board.docs["f"][1][1]["topSolderExpansion"] = 3
    for expected, refs in [
        (None, {"R1", "R2"}),
        ("old", {"R1", "R2"}),
        (digest, {"R1"}),
    ]:
        with pytest.raises(ValueError):
            save_candidate(
                None, seed, dest, board, expected_digest=expected, footprint_refs=refs
            )
        assert not dest.exists()
    result = save_candidate(
        None, seed, dest, board, expected_digest=digest, footprint_refs={"R1", "R2"}
    )
    assert result.read_bytes() == MANIFEST.replace(b'"seed"', b'"new"')
    assert (
        Project.read(result).documents["f"][0].of("PAD")[0].body["topSolderExpansion"]
        == 3
    )
    assert Project.read(seed).digest == digest


def test_only_declared_silk_may_change(seed, tmp_path, board):
    from easyeda_powertoys.candidate import save_candidate
    from easyeda_powertoys.fabrication import silk_path

    dest = tmp_path / "new"
    kwargs = {"expected_digest": Project.read(seed).digest, "movable": {"R1"}}
    board.place({"R1": (3, 1, 45)}, movable={"R1"})
    board.flip("R1", movable={"R1"})
    silk_path(board, "stroke", [(0, 0), (2, 2)], width=0.1)
    board.doc[-1][1]["x"] = 8
    with pytest.raises(ValueError):
        save_candidate(None, seed, dest, board, **kwargs)
    assert not dest.exists()
    board.silkscreen("label", (2.54, 2.54))
    result = save_candidate(None, seed, dest, board, **kwargs)
    pcb = Project.read(result).board().pcb
    assert pcb.of("STRING")[0].body["x"] == pytest.approx(100)
    assert pcb.of("POLY")[0].body["width"] == pytest.approx(0.1 / 0.0254)
    assert pcb.of("COMPONENT")[0].body["layerId"] == 2


def test_unlisted_schematic_user_blocks_shared_change(seed, tmp_path, board):
    from easyeda_powertoys.candidate import save_candidate
    from easyeda_powertoys.native import encode_documents

    obj = json.loads(seed.read_bytes())
    obj["profile"]["schematics"] = {"s": {"uuid": "s", "board": "b"}}
    obj["profile"]["sheets"] = {"page": {"uuid": "page", "schematic_uuid": "s"}}
    seed.write_text(json.dumps(obj))
    page = [
        ({"type": "DOCHEAD"}, {"uuid": "page", "docType": "SCH_PAGE"}),
        ({"type": "COMPONENT", "id": "u"}, {}),
        (
            {"type": "ATTR", "id": "fp"},
            {"parentId": "u", "key": "Footprint", "value": "f"},
        ),
        (
            {"type": "ATTR", "id": "ref"},
            {"parentId": "u", "key": "Designator", "value": "R3"},
        ),
    ]
    (seed.parent / "a.esch2").write_text(
        encode_documents(
            {
                "s": [({"type": "DOCHEAD"}, {"uuid": "s", "docType": "SCH"})],
                "page": page,
                "f": board.docs["f"],
            }
        )
    )
    digest = Project.read(seed).digest
    board.docs["f"][1][1]["topSolderExpansion"] = 1
    with pytest.raises(ValueError):
        save_candidate(
            None,
            seed,
            tmp_path / "new",
            board,
            expected_digest=digest,
            footprint_refs={"R1", "R2"},
        )
    assert not (tmp_path / "new").exists()


def test_network_changes_require_consent_even_if_pin_map_is_unchanged(
    seed, tmp_path, board
):
    from easyeda_powertoys.candidate import save_candidate
    from easyeda_powertoys.native import encode_documents

    key = json.dumps(["NET", "N"])
    board.doc.append(
        ({"type": "NET", "id": key}, {"retLine": True, "differentialName": None})
    )
    (seed.parent / "pcb/a.epcb2").write_text(encode_documents(board.docs))
    digest = Project.read(seed).digest
    board.doc[-1][1]["differentialName"] = "pair"
    dest = tmp_path / "pair"
    with pytest.raises(ValueError):
        save_candidate(None, seed, dest, board, expected_digest=digest)
    assert not dest.exists()
    output = save_candidate(
        None, seed, dest, board, expected_digest=digest, network_ids={("NET", key)}
    )
    assert Project.read(output).board().pcb.net("N").body["differentialName"] == "pair"


def test_delete_and_append_preserve_unknown_field_bytes(seed):
    stream = Project.read(seed).streams["pcb/a.epcb2"]
    docs = stream.documents()
    body = docs["p"][-1][1]
    del body["extra"]
    assert patch(stream, docs) == PCB.replace(b', "extra":42.0', b"")
    del body["retLine"]
    body["kind"] = "new"
    assert patch(stream, docs) == PCB[: PCB.index(b', "ret')] + b',"kind":"new" }|  '


def test_nested_deletions_leave_opaque_values_intact(seed):
    source = PCB.replace(
        b'"extra":42.0', b'"extra":{ "x" : 1e0, "y": 2, "z": [1.00, "ok"] }'
    )
    (seed.parent / "pcb/a.epcb2").write_bytes(source)
    stream = Project.read(seed).streams["pcb/a.epcb2"]
    docs = stream.documents()
    nested = docs["p"][-1][1]["extra"]
    del nested["y"]
    nested["z"][1] = "changed"
    assert patch(stream, docs) == source.replace(b', "y": 2', b"").replace(
        b'"ok"', b'"changed"'
    )


def test_independent_document_edits_preserve_source_and_siblings(seed):
    project = Project.read(seed)
    stream = project.streams["pcb/a.epcb2"]
    first, second = stream.documents(), stream.documents()
    head, body = first["p"][-1]
    head["comment"] = "changed"
    body["future"][0]["retLine"] = False
    net = project.board().pcb.net("N||1")
    assert net.header["comment"] == "⚡||☀"
    assert net.body["future"][0]["retLine"] is True
    assert patch(stream, second) == PCB
    with pytest.raises(ValueError, match="header"):
        patch(stream, first)


def test_reused_documents_never_bind_distinct_candidates(board):
    from easyeda_powertoys.candidate import changes
    from easyeda_powertoys.design import Design

    left = Design(board.docs)
    right = Design(board.docs)
    left.place({"R1": (1, 2, 90)}, movable={"R1"})
    assert board.pose("R1") == right.pose("R1") == (0, 0, 0)
    assert changes(board, left)["moved"] == ["R1"]
    right.parts["R1"][2][1][1]["defaultPad"]["width"] = 7
    assert right.parts["R2"][2][1][1]["defaultPad"]["width"] == 7
    assert left.parts["R1"][2][1][1]["defaultPad"]["width"] == 10
    assert changes(board, right)["footprints"] == ["R1", "R2"]


def test_fork_from_edited_state_is_independent(board):
    board.place({"R1": (1, 2, 90)}, movable={"R1"})
    child = board.fork()
    assert child.pose("R1") == board.pose("R1")
    assert child.authorized == board.authorized
    with pytest.raises(RuntimeError):
        child.place({"R2": (2, 3, 0)}, movable={"R2"})
        child.doc[0][0]["ticket"] = 55
        raise RuntimeError("discard candidate")
    assert board.pose("R2") == (0, 0, 0)
    assert "ticket" not in board.doc[0][0]
    assert ("ATTR", "R2Designator") not in board.authorized
    assert child.parts["R1"][2] is child.parts["R2"][2]
    assert child.parts["R1"][2] is not board.parts["R1"][2]


def test_foreign_record_and_tampered_pad_net_are_rejected(seed, board):
    from easyeda_powertoys.candidate import changes

    base = Project.read(seed)
    sibling = Project.read(seed)
    first = base.board().pcb.of("COMPONENT")[0]
    assert first is not sibling.board().pcb.of("COMPONENT")[0]
    edit = sibling.edit(expected_digest=sibling.digest)
    with pytest.raises(ValueError):
        edit.set(first, "retLine", expected=False, value=True)
    assert edit.updates() == {}
    other = board.fork()
    next(b for h, b in other.doc if h["type"] == "PAD_NET")["padNet"] = "N"
    with pytest.raises(ValueError, match="Unapproved source record"):
        changes(board, other)
    assert not any(board.nets.values())
