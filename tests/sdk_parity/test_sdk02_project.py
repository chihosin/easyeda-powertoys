import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from easyeda_powertoys import EasyEDAProject, Project


def head(kind, uid):
    return '{"type":"DOCHEAD"}||' + json.dumps({"docType": kind, "uuid": uid}) + "|\n"


@pytest.fixture
def manifest(tmp_path):
    folder = tmp_path / "folder"
    members = folder / "nested"
    members.mkdir(parents=True)
    profile = {
        "boards": {k: {"uuid": k, "title": "Same"} for k in ("a", "b")},
        "pcbs": {"p": {"uuid": "p", "board": "a"}},
        "schematics": {"s": {"uuid": "s", "board": "a"}},
        "sheets": {"q": {"uuid": "q", "schematic_uuid": "s"}},
    }
    path = folder / "demo.eprj3"
    path.write_text(json.dumps({"profile": profile}))
    for suffix, kind, uid in (
        ("epcb2", "PCB", "p"),
        ("ecfg", "SCH", "s"),
        ("esch2", "SCH_PAGE", "q"),
        ("eins", "INSTANCE", "s_$q"),
    ):
        (members / f"doc.{suffix}").write_text(head(kind, uid))
    return path


def test_project_snapshot(manifest):
    project = EasyEDAProject.from_file(path=str(manifest))
    assert isinstance(project.source, Project)
    assert set(project.source.boards) == {"a", "b"}
    assert project.project_path == manifest
    assert project.member_path is None
    assert project.digest == Project.read(manifest).digest
    assert project.text_variables == {"@Project Name": "demo"}
    assert project.get_text_variable(name="@Project Name") == "demo"
    assert project.get_text_variable("@Board Name", default="unknown") == "unknown"
    assert project.get_text_variable("missing") == ""


@pytest.mark.parametrize("suffix", ["epcb2", "ecfg", "esch2", "eins"])
def test_relative_member(manifest, monkeypatch, suffix):
    monkeypatch.chdir(manifest.parent)
    member = Path("nested") / f"doc.{suffix}"
    project = EasyEDAProject.from_file(member)
    assert project.project_path == manifest
    assert project.member_path == manifest.parent / member


def test_duplicate_live_records(manifest):
    member = manifest.parent / "nested/doc.epcb2"
    record = '{"type":"LINE","id":"x"}||{}|\n'
    deletion = '{"type":"LINE","id":"x"}||\n'
    member.write_text(head("PCB", "p") + record * 2)
    with pytest.raises(ValueError):
        EasyEDAProject.from_file(manifest)
    member.write_text(head("PCB", "p") + record + deletion + record)
    assert EasyEDAProject.from_file(member).member_path == member


def test_missing_and_nested_manifests(manifest):
    member = manifest.parent / "nested/doc.epcb2"
    nested = member.with_suffix(".eprj3")
    nested.write_bytes(manifest.read_bytes())
    with pytest.raises(ValueError):
        EasyEDAProject.from_file(member)
    nested.unlink()
    manifest.unlink()
    with pytest.raises(ValueError):
        EasyEDAProject.from_file(member)


@pytest.mark.parametrize(
    "suffix,kind,uid",
    [
        ("txt", "PCB", "p"),
        ("epcb2", "FOOTPRINT", "f"),
        ("ecfg", "SCH", "foreign"),
        ("eins", "INSTANCE", "s_$unknown"),
    ],
)
def test_unbound_entry(manifest, suffix, kind, uid):
    member = manifest.parent / f"extra.{suffix}"
    member.write_text(head(kind, uid))
    with pytest.raises(ValueError):
        EasyEDAProject.from_file(member)


def test_path_escape_and_linked_ancestor(manifest, tmp_path):
    alias = tmp_path / "linked"
    alias.symlink_to(manifest.parent, target_is_directory=True)
    with pytest.raises(ValueError):
        EasyEDAProject.from_file(alias / "nested/doc.epcb2")
    with pytest.raises(ValueError):
        EasyEDAProject.from_file(manifest.parent / "nested/../demo.eprj3")


def test_manifest_rejects_dangling_instance(manifest):
    (manifest.parent / "nested/doc.eins").write_text(head("INSTANCE", "s_$missing"))
    with pytest.raises(ValueError):
        EasyEDAProject.from_file(manifest)


def test_explicit_project_cannot_bind_foreign_member(manifest, tmp_path):
    member = tmp_path / "doc.epcb2"
    member.write_text(head("PCB", "p"))
    with pytest.raises(ValueError):
        EasyEDAProject(Project.read(manifest), member)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS system aliases")
@pytest.mark.parametrize("folder", ["/tmp", "/var/tmp"])
def test_system_temp_alias(folder):
    with TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / "demo.eprj3"
        path.write_text('{"profile":{}}')
        assert EasyEDAProject.from_file(path).project_path == path.resolve()
        link = path.parent / "alias"
        link.symlink_to(path.parent, target_is_directory=True)
        with pytest.raises(ValueError):
            EasyEDAProject.from_file(link / path.name)
