"""Library identity, portability, integrity and pinned re-link operations."""

import pytest
from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import compact
from easyeda_powertoys.library import Library, load_bundle, relink


def record(kind, ident, **body):
    return (
        compact({"type": kind, "id": ident, "ticket": 1})
        + "||"
        + compact(body)
        + "|\r\n"
    )


def project(root, suffix, rev="v1", model="", bad=False):
    root.mkdir()
    path = root / "a.eprj3"
    path.write_text(
        '{"profile":{"boards":{"b":{"uuid":"b","title":"b"}},"pcbs":{"pcb":{"board":"b","uuid":"pcb"}}}}'
    )
    s, f, d = "s" + suffix, "f" + suffix, "d" + suffix

    def doc(kind, uid):
        return record("DOCHEAD", "head", docType=kind, uuid=uid, version=rev)

    text = doc("SYMBOL", s) + record(
        "META", "META", docType=2, title="same", source="symbol"
    )
    text += doc("FOOTPRINT", f) + record(
        "META", "META", title="same", source="footprint"
    )
    text += record("PAD", "p", num="1", centerX=2, centerY=-1)
    text += doc("DEVICE", d) + record(
        "META",
        "META",
        title="part",
        source="device",
        attributes={
            "Symbol": f if bad else s,
            "Footprint": f,
            "3D Model": model,
            "3D Model Transform": "10,20,30,0,0,0,0,0,0",
        },
    )
    text += doc("PCB", "pcb") + record("COMPONENT", "owner", attrs={})
    for k, v in (("Device", d), ("Footprint", f), ("Designator", "R1")):
        text += record("ATTR", k, parentId="owner", key=k, value=v)
    (root / "a.epcb2").write_bytes(text.encode())
    return Project.read(path)


def test_revision_identity_and_atomic_replay(tmp_path):
    bundle = tmp_path / "library"
    a = project(tmp_path / "one", "1")
    b = project(tmp_path / "two", "2")
    assert Library(a).extract(bundle)["created"] == 3
    assert Library(a).extract(bundle)["created"] == 0
    edit = relink(b, bundle, expected_digest=b.digest)
    assert len(edit.preview()["actions"]) == 3
    assert b'"value":"d1"' in edit.updates()["a.epcb2"]
    assert Project.read(b.manifest).files == b.files
    with pytest.raises(ValueError, match="Stale"):
        relink(b, bundle, expected_digest=a.digest)
    other = project(tmp_path / "old", "3", "v2")
    with pytest.raises(ValueError, match="revision"):
        relink(other, bundle, expected_digest=other.digest)
    next((bundle / "objects").iterdir()).write_bytes(b"bad")
    with pytest.raises(ValueError, match="integrity"):
        load_bundle(bundle)
    with pytest.raises(ValueError):
        Library(a).extract(bundle)


def test_wrong_binding_and_missing_models(tmp_path):
    p = project(tmp_path / "one", "1", model="missing.step", bad=True)
    issues = Library(p).health()["issues"]
    assert {x["code"] for x in issues} >= {"WRONG_BINDING", "MISSING_MODEL"}
    with pytest.raises(ValueError, match="binding"):
        Library(p).extract(tmp_path / "rejected")
    assert not (tmp_path / "rejected").exists()


def test_relative_models_are_portable_without_absolute_reads(tmp_path):
    p = project(tmp_path / "one", "1", model="part.step")
    (p.manifest.parent / "part.step").write_bytes(
        b"ISO-10303-21;\nDATA;\nENDSEC;\nEND-ISO-10303-21;"
    )
    p = Project.read(p.manifest)
    lib = Library(p)
    assert lib.health()["models"][0]["status"] == "project_file"
    lib.extract(tmp_path / "library", include_models=True)
    index = load_bundle(tmp_path / "library")
    assert len(index["models"]) == 1
    assert len(list((tmp_path / "library/models").iterdir())) == 1
    q = project(
        tmp_path / "two", "2", model=str((p.manifest.parent / "part.step").absolute())
    )
    assert Library(q).health()["models"][0]["status"] == "external"
    assert Library(q).health(require_embedded=True)["issues"]
    assert not Library(q).health()["native_embedding"]
