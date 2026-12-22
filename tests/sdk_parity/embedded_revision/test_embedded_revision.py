import json

import pytest
from easyeda_powertoys import Project


def replica(kind="FOOTPRINT", start=10):
    return [
        (
            {"type": "DOCHEAD", "ticket": 9},
            {"docType": kind, "uuid": "lib", "client": "a" * 16, "version": "123"},
        ),
        ({"type": "META", "id": "META", "ticket": start}, {"title": "part"}),
        ({"type": "PAD", "id": "p", "ticket": start + 1}, {"custom": [1, "a"]}),
    ]


def load(folder, left, right):
    manifest = folder / "p.eprj3"
    manifest.write_text('{"profile":{}}')
    for name, rows in (("a.epcb2", left), ("b.esch2", right)):
        text = "".join(
            f"{json.dumps(h)}||{json.dumps(b) if b is not None else ''}|\r\n"
            for h, b in rows
        )
        (folder / name).write_bytes(text.encode())
    return Project.read(manifest)


@pytest.mark.parametrize("kind", ["SYMBOL", "DEVICE", "FOOTPRINT", "BLOB"])
def test_reembedded_library_keeps_both_streams_and_deleted_records(tmp_path, kind):
    left = replica(kind)
    left.extend(
        [
            ({"type": "X", "id": "old"}, {"unused": 1}),
            ({"type": "X", "id": "old"}, None),
        ]
    )
    project = load(tmp_path, left, replica(kind, 40))
    assert [d.atoms[1].header["ticket"] for d in project.documents["lib"]] == [10, 40]
    assert len(project.streams["a.epcb2"].atoms) == 5
    for name, stream in project.streams.items():
        assert stream.encode() == (tmp_path / name).read_bytes()


@pytest.mark.parametrize("reverse", [False, True])
def test_per_record_client_and_first_ticket_keep_provenance(tmp_path, reverse):
    left, right = replica(), replica()
    left[2][0]["ticket"] = 3
    right[2][0].update(client="b" * 16, firstTicket=3)
    project = load(tmp_path, right, left) if reverse else load(tmp_path, left, right)
    assert [d.atoms[2].header for d in project.documents["lib"]] == [
        rows[2][0] for rows in ((right, left) if reverse else (left, right))
    ]


@pytest.mark.parametrize(
    "change",
    [
        lambda rows: rows[0][1].update(version="124"),
        lambda rows: rows[0][1].pop("client"),
        lambda rows: rows[1][0].update(ticket=-1),
        lambda rows: rows[1][0].update(ticket=True),
        lambda rows: rows[1][0].pop("ticket"),
        lambda rows: rows[1][0].update(client="bad"),
        lambda rows: rows[1][0].update(firstTicket=7),
        lambda rows: rows[1][0].update(ticket=33),
        lambda rows: rows[2][0].update(id="q"),
        lambda rows: rows[2][0].update(future=1),
        lambda rows: rows[2][1].update(custom=[True, "a"]),
        lambda rows: rows[2][1].update(custom=[1, "b"]),
        lambda rows: rows[2][1].update(client="b" * 16),
        lambda rows: rows.insert(1, rows.pop()),
        lambda rows: rows.pop(),
    ],
)
def test_conflicting_replica_is_rejected(tmp_path, change):
    right = replica(start=40)
    change(right)
    with pytest.raises(ValueError, match="Conflicting definition"):
        load(tmp_path, replica(), right)


@pytest.mark.parametrize(
    "field,value", [("version", ""), ("client", "bad"), ("docType", "CONFIG")]
)
def test_unverified_documents_cannot_move_record_clocks(tmp_path, field, value):
    left, right = replica(), replica(start=40)
    for rows in (left, right):
        rows[0][1][field] = value
    with pytest.raises(ValueError, match="Conflicting definition"):
        load(tmp_path, left, right)


@pytest.mark.parametrize("shift", [0, 30])
def test_boolean_change_is_not_an_integer_in_header_or_body(tmp_path, shift):
    left = replica()
    left[0][1]["extra"] = {"size": 1}
    right = replica(start=10 + shift)
    right[0][1]["extra"] = {"size": True}
    with pytest.raises(ValueError, match="Conflicting definition"):
        load(tmp_path, left, right)
    right[0][1]["extra"] = {"size": 1}
    right[2][1]["custom"][0] = True
    with pytest.raises(ValueError, match="Conflicting definition"):
        load(tmp_path, left, right)


@pytest.mark.parametrize("first", [False, -1, 2, None])
def test_first_ticket_must_trace_the_peer_record(tmp_path, first):
    left, right = replica(), replica()
    left[2][0]["ticket"] = 3
    right[2][0].update(client="b" * 16, firstTicket=first)
    with pytest.raises(ValueError, match="Conflicting definition"):
        load(tmp_path, left, right)


def test_equal_active_rows_after_tombstone_keep_original_lines(tmp_path):
    a, b = replica(), replica()
    a[1:1] = [
        ({"type": "X", "id": "old"}, {"value": 1}),
        ({"type": "X", "id": "old"}, None),
    ]
    project = load(tmp_path, a, b)
    assert [d.atoms[1].line for d in project.documents["lib"]] == [4, 2]
    b[0][1]["version"] = "different"
    with pytest.raises(ValueError, match="Conflicting definition"):
        load(tmp_path, a, b)


def test_unsorted_fields_compare_types_at_any_depth(tmp_path):
    left, right = replica(), replica()
    left[2][1]["future"] = {"b": 1, "a": [{"active": True}]}
    right[2][1]["future"] = {"a": [{"active": True}], "b": 1}
    assert len(load(tmp_path, left, right).documents["lib"]) == 2
    right[2][1]["future"]["a"][0]["active"] = 1
    with pytest.raises(ValueError, match="Conflicting definition"):
        load(tmp_path, left, right)
