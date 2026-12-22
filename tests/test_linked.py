"""Unambiguous cross-document changes by physical component ID."""

import pytest
from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import Stream, compact
from easyeda_powertoys.linked import linked_properties


def record(kind, uid, **body):
    header = {"type": kind, "id": uid, "ticket": 1}
    return compact(header) + "||" + compact(body) + "|\r\n"


def sample(root, uid="stable"):
    profile = {
        "boards": {"b": {"uuid": "b", "title": "Board"}},
        "pcbs": {"p": {"uuid": "p", "board": "b"}},
        "schematics": {"s": {"uuid": "s", "board": "b"}},
        "sheets": {"a": {"uuid": "a", "title": "Page", "schematic_uuid": "s"}},
    }
    path = root / "linked.eprj3"
    path.write_text(compact({"profile": profile}))
    (root / "s.ecfg").write_text(record("DOCHEAD", "h", docType="SCH", uuid="s"))
    for schematic, doc, name in ((True, "a", "page.esch2"), (False, "p", "pcb.epcb2")):
        text = record(
            "DOCHEAD", "h", docType="SCH_PAGE" if schematic else "PCB", uuid=doc
        )
        text += record(
            "COMPONENT",
            "i",
            partId="1",
            locked=False,
            x=1,
            y=1,
            layerId=1,
            attrs={"Unique ID": uid if schematic else "stable"},
        )
        for key, val in (("Designator", "R1"), ("Note", "old")):
            text += record(
                "ATTR",
                key,
                parentId="i",
                key=key,
                value=val,
                locked=False,
                x=0,
                y=0,
                layerId=3,
                valueVisible=False,
                keyVisible=False,
            )
        if schematic:
            text += record("ATTR", "sym", parentId="i", key="Symbol", value="sym")
            text += record("DOCHEAD", "h", docType="SYMBOL", uuid="sym")
            text += record("META", "META", docType=2)
            text += record("PART", "1")
        (root / name).write_text(text)
    return Project.read(path)


def test_sync_values_and_deletions(tmp_path):
    source = sample(tmp_path)
    edit = linked_properties(
        source,
        ["r1"],
        expected_digest=source.digest,
        set_props={"Note": "new", "Review": "yes"},
        expected={"Note": "old"},
    )
    assert edit.preview()["components"] == {"R1": "stable"}
    assert (
        len(edit.preview()["actions"]) == len(edit.preview()["schematic_actions"]) == 2
    )
    assert set(edit.updates()) == {"page.esch2", "pcb.epcb2"}
    for raw in edit.updates().values():
        attrs = {
            a.body["key"]: a.body["value"]
            for a in Stream.parse(raw).atoms
            if a.key[1] == "ATTR"
        }
        assert attrs["Note"] == "new" and attrs["Review"] == "yes"
    assert Project.read(source.manifest).digest == source.digest
    delete = linked_properties(
        source, ["R1"], expected_digest=source.digest, delete=["Note"]
    )
    assert all(b'"Note"' not in raw for raw in delete.updates().values())
    (tmp_path / "other").write_text("changed")
    with pytest.raises(ValueError, match="Stale"):
        edit.updates()


@pytest.mark.parametrize(
    ("uid", "key", "refs", "reason"),
    [
        ("different", "Note", ["R1"], "identity"),
        ("stable", "Unique ID", ["R1"], "protected"),
        ("stable", "Note", ["r1", "R1"], "unique"),
        ("stable", "Note", ["R2"], "Missing"),
    ],
)
def test_reject_link_confusion(tmp_path, uid, key, refs, reason):
    source = sample(tmp_path, uid)
    with pytest.raises(ValueError, match=reason):
        linked_properties(
            source, refs, expected_digest=source.digest, set_props={key: "value"}
        )
