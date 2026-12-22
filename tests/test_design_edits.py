import pytest
from easyeda_powertoys import EasyEDADesign, Project
from easyeda_powertoys.easyeda_design import StaleDesignError
from easyeda_powertoys.eprj3 import Stream
from test_assembly import saved


def design(tmp_path):
    return EasyEDADesign.from_file(saved(tmp_path).manifest)


def test_properties_and_reversal(tmp_path):
    d = design(tmp_path)
    a = d.fork()
    (fp,) = a.pcb.footprints
    assert not fp.set_property_value("Trial", "1")
    assert not a.updates()
    assert fp.set_property_value("Trial", "1", create=True)
    p = fp.get_property_object("Trial")
    assert p is fp.upsert_property("Trial", "2")
    p.value = "3"
    assert fp.get_property("Trial") == "3"
    assert a.preview() == a.preview() == a.pcb.preview()
    assert not d.preview()["actions"]
    assert d.pcb.footprints[0].get_property("Trial") is None
    b = a.fork()
    assert b.pcb.footprints[0].remove_property("Trial")
    assert not b.updates()
    assert not b.pcb.footprints[0].remove_property("Trial")
    with pytest.raises(ValueError, match="Detached"):
        _detached(b)
    data = a.updates()
    (name,) = data
    assert data[name].startswith((tmp_path / "seed" / name).read_bytes())
    rows = Stream.parse(data[name]).active["P"]
    assert [r.body["value"] for r in rows if r.body.get("key") == "Trial"] == ["3"]
    assert fp.remove_property("Trial")
    assert a.updates() == {}
    fp.get_property_object("Note").value = "edit"
    assert a.preview()["actions"][0]["expected"] == {"value": "keep"}
    assert fp.remove_property("Note")
    assert a.preview()["actions"][0]["value"] is None
    fp.upsert_property("Note", "keep")
    assert a.updates() == {}
    assert Project.read(d.project_path).digest == d.version


def _detached(b):
    f = b.pcb.footprints[0]
    q = f.upsert_property("X", "1")
    f.remove_property("X")
    q.value = "2"


def test_denied_and_retry(tmp_path):
    d = design(tmp_path)
    f = d.pcb.footprints[0]
    with pytest.raises(ValueError, match="protected"):
        f.upsert_property("Reference", "other")
    with pytest.raises(ValueError, match="Stale"):
        f.change_property("Note", "new", expected="wrong")
    assert not d.updates()
    f.change_property("Note", "new", expected="keep")
    with pytest.raises(PermissionError):
        d.save_copy(
            tmp_path / "out",
            client=None,
            expected_digest=d.version,
            allow_properties={("U1", "Other")},
        )
    with pytest.raises(StaleDesignError):
        d.save_copy(
            tmp_path / "out",
            client=None,
            expected_digest="bad",
            allow_properties={("U1", "Note")},
        )
    with pytest.raises(ValueError, match="save_copy"):
        d.pcb.save(d.project_path)
    assert not (tmp_path / "out").exists()
    q = tmp_path / "seed" / "extra"
    q.write_text("changed")
    with pytest.raises(StaleDesignError):
        d.updates()
    q.unlink()
    assert d.updates()
    assert d.diff(d.fork()) == []
    other = d.fork()
    other.pcb.footprints[0].upsert_property("Note", "changed")
    assert len(d.diff(other)) == 1
    with pytest.raises(AttributeError):
        f.properties.append(None)


def test_multi(tmp_path):
    d = design(tmp_path)
    f = d.pcb.footprints[0]
    f.upsert_property("Key", "before")
    f.upsert_property("Expression", "={Key}")
    assert f.get_property("Expression") == "before"
    f.get_property_object("Key").value = "after"
    assert f.get_property("Expression") == "after"
    f.remove_property("Note")
    actions = d.preview()["actions"]
    assert len(actions) == 3
    actions[0]["ref"] = "v"
    assert all(x["ref"] == "U1" for x in d.preview()["actions"])
