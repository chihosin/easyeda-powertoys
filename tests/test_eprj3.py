import json

import pytest
from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import Stream


def test_lossless():
    raw = (
        '\ufeff{"type":"DOCHEAD"}||{"uuid":"p"}|\r\n'
        '{"type":"FUTURE","id":"a"}||{"name":"⚡||☀","groupID":null}|\r\n'
        '{"type":"FUTURE","id":"a"}||\r\n'
        '{"type":"ATTR","id":"a"}||{"groupId":"abc"}|'
    ).encode()
    stream = Stream.parse(raw)
    assert stream.encode() == raw
    assert [h["type"] for h, r in stream.documents()["p"]] == ["DOCHEAD", "ATTR"]


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "seed"
    root.mkdir()
    manifest = root / "seed.eprj3"
    manifest.write_text(
        json.dumps(
            {
                "profile": {
                    "boards": {"b": {"uuid": "b", "title": "Same"}},
                    "pcbs": {"p": {"uuid": "p", "board": "b"}},
                }
            }
        )
    )
    (root / "one.epcb2").write_bytes(
        b'{"type":"DOCHEAD"}||{"docType":"PCB","uuid":"p"}|\r\n{"type":"NET","id":"[\\"NET\\",\\"n\\"]"}||{"retLine":true}|'
    )
    return manifest


def test_multi(folder):
    manifest = json.loads(folder.read_text())
    profile = manifest["profile"]
    profile["boards"]["b2"] = {"uuid": "b2", "title": "Same"}
    profile["pcbs"]["q"] = {"uuid": "q", "board": "b2"}
    folder.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="Broken pcbs reference q"):
        Project.read(folder)
    raw = (folder.parent / "one.epcb2").read_bytes()
    (folder.parent / "two.epcb2").write_bytes(raw.replace(b'"p"', b'"q"'))
    project = Project.read(folder)
    with pytest.raises(ValueError, match="UUID"):
        project.board()
    assert project.board("b2").pcb.net("n").uuid == "q"
    assert project.board("b").pcb.net("n").uuid == "p"


@pytest.mark.parametrize(
    "bad", [b"broken", b'{"type":"X"}||{"v":2,"v":3}|', b'{"type":"X"}||{"v":NaN}|']
)
def test_bad_row(bad):
    with pytest.raises(ValueError, match=r"pcb:2 \[p\]"):
        Stream.parse(b'{"type":"DOCHEAD"}||{"uuid":"p"}|\n' + bad, "pcb")


def test_guarded_copy(folder, monkeypatch):
    project = Project.read(folder)
    net = project.board().pcb.net("n")
    with pytest.raises(ValueError):
        project.edit(expected_digest="old")
    edit = project.edit(expected_digest=project.digest)
    with pytest.raises(ValueError):
        edit.set(net, "retLine", expected=False, value=True)
    with pytest.raises(ValueError):
        edit.set(net, "differentialName", expected=None, value="pair")
    edit.set(net, "retLine", expected=True, value=False)
    dest = folder.parent.parent / "new"

    def interrupt(client, path):
        raise InterruptedError()

    monkeypatch.setattr("easyeda_powertoys.native.validate_source", interrupt)
    with pytest.raises(InterruptedError):
        edit.write_copy(dest, client=None)
    assert not dest.exists()
    monkeypatch.setattr("easyeda_powertoys.native.validate_source", lambda *a: None)
    path = edit.write_copy(dest, client=None)
    assert Project.read(path).board().pcb.net("n").body["retLine"] is False
    with pytest.raises(ValueError):
        edit.write_copy(dest, client=None)
    assert Project.read(folder).digest == project.digest
    (folder.parent / "config.ecfg").write_bytes(b'{"type":"DOCHEAD"}||{"uuid":"u"}|')
    with pytest.raises(ValueError, match="Stale"):
        edit.write_copy(dest.with_name("stale"), client=None)


def test_publish_conflict(folder, monkeypatch):
    p = Project.read(folder)
    edit = p.edit(expected_digest=p.digest)
    edit.set(p.board().pcb.net("n"), "retLine", expected=True, value=False)
    dest = folder.parent.parent / "competing"
    monkeypatch.setattr(
        "easyeda_powertoys.native.validate_source", lambda *a: dest.mkdir()
    )
    with pytest.raises(FileExistsError):
        edit.write_copy(dest, client=None)
    assert not list(dest.iterdir())


def test_rule_selection():
    from easyeda_powertoys.electrical import resolve_rule

    region = {"name": "Z", "Track": "wide"}
    rs = {
        "configuration": {
            "config": {
                "Physics": {
                    "Track": {
                        k: {"unit": "mm", "isSetDefault": k == "base"}
                        for k in ["base", "wide", "thin"]
                    }
                }
            }
        },
        "net": [{"name": "a", "Track": "thin"}],
        "region": [region],
        "net_by_net": {"Track": [{}]},
    }
    assert resolve_rule(rs, "Physics", "Track", "a")["rule"] == "thin"
    assert (
        resolve_rule(rs, "Physics", "Track", "b", regions=[region])["source"]
        == "region:Z"
    )
    with pytest.raises(ValueError, match="priority.*mm"):
        resolve_rule(rs, "Physics", "Track", "a", regions=[region])
    with pytest.raises(ValueError, match="net-to-net"):
        resolve_rule(rs, "Physics", "Track", "a", peer="b")


def test_receipt_and_drill_negatives():
    from easyeda_powertoys.delivery import match_drills
    from easyeda_powertoys.native import seal, verified

    a = seal({"schema": "native-check/2", "rules": {"min": 0.15}})
    verified(a, "native-check/2")
    a["rules"]["min"] = 0.1
    with pytest.raises(ValueError):
        verified(a, "native-check/2")
    with pytest.raises(ValueError):
        verified({"schema": "native-check/1"}, "native-check/2")
    with pytest.raises(ValueError):
        match_drills([(0, 0, 0.2, 0.2)], [])
    with pytest.raises(ValueError):
        match_drills([(0, 0, 0.2, 0.5)], [(0, 0, 0.5, 0.2)])


def test_replace_record_kind_before_unmodified_line(folder):
    from easyeda_powertoys.transaction import patch

    stream = Project.read(folder).streams["one.epcb2"]
    docs = stream.documents()
    docs["p"].insert(1, ({"type": "FILL", "id": "a"}, {"width": 0}))
    result = patch(stream, docs)
    assert (
        result.endswith(stream.lines[-1]) and Stream.parse(result).documents() == docs
    )


def test_overflow_in_unknown_source_record():
    with pytest.raises(ValueError, match="future:2"):
        Stream.parse(
            b'{"type":"DOCHEAD"}||{"uuid":"u"}|\n{"type":"Y"}||{"f":1e999}|', "future"
        )


@pytest.mark.parametrize("kind", ["SYMBOL", "DEVICE", "FOOTPRINT", "BLOB"])
def test_library_copies_can_have_distinct_save_tickets(folder, kind):
    a = (
        '{"type":"DOCHEAD","ticket":1}||'
        '{"uuid":"lib","docType":"KIND","version":"23","updateTime":8}|\n'
        '{"type":"META","ticket":7,"id":"META"}||{"title":"lib"}|'
    ).replace("KIND", kind)
    b = a.replace('"ticket":1', '"ticket":4').replace(
        '"updateTime":8', '"updateTime":9'
    )
    (folder.parent / "first.esch2").write_text(a)
    copy = folder.parent / "second.esch2"
    copy.write_text(b)
    p = Project.read(folder)
    assert len(p.documents["lib"]) == 2
    assert p.streams[copy.name].encode() == b.encode()
    for change in (
        b.replace('"23"', '"24"'),
        b.replace('"title":"lib"', '"title":"wrong"'),
        b.replace('"ticket":7', '"ticket":8'),
        b.replace('"uuid"', '"future":0,"uuid"'),
    ):
        copy.write_text(change)
        with pytest.raises(ValueError, match="Conflicting definition"):
            Project.read(folder)


@pytest.mark.parametrize(
    "body",
    [
        None,
        {},
        {"profile": []},
        {"profile": {"boards": {"a": None}}},
        {"profile": {"boards": {"a": {"uuid": "a"}}}},
    ],
)
def test_malformed_manifest_is_a_project_error(folder, body):
    from easyeda_powertoys.eprj3 import InvalidProfile

    folder.write_text(json.dumps(body))
    with pytest.raises(InvalidProfile):
        Project.read(folder)


def test_versioned_library_replicas_keep_original_client_ids(folder):
    raw = (
        '{"type":"DOCHEAD"}||{"docType":"DEVICE","uuid":"lib","version":"23",'
        '"client":"3b80471af6f26b44"}|\n{"type":"META","id":"k"}||{"title":"same"}|'
    )
    first = folder.parent / "a.esch2"
    other = folder.parent / "b.esch2"
    first.write_text(raw)
    second = raw.replace("3b80471af6f26b44", "e07b1ced073ead67")
    other.write_text(second)
    project = Project.read(folder)
    assert project.streams[first.name].encode() == raw.encode()
    assert project.streams[other.name].encode() == second.encode()
    for bad in (
        second.replace("e07b1ced073ead67", "bad"),
        second.replace("same", "other"),
        second.replace('"23"', '"24"'),
        second.replace(',"client":"e07b1ced073ead67"', ""),
    ):
        other.write_text(bad)
        with pytest.raises(ValueError, match="Conflicting definition"):
            Project.read(folder)
