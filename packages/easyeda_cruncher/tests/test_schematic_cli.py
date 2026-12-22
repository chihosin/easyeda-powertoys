import json
import os
import subprocess
from pathlib import Path

import pytest
from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import compact
from easyeda_powertoys.schematic import Schematic


def run(command, *args, status=0):
    process = subprocess.run(
        [command, *args],
        capture_output=True,
        check=False,
        timeout=12,
        env={**os.environ, "PATH": ""},
    )
    assert process.returncode == status, process
    if status == 2:
        assert b"usage:" in process.stderr
        return
    assert not process.stderr
    return json.loads(process.stdout)


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "Template"
    root.mkdir()
    manifest = root / "Template.eprj3"
    profile = {
        "boards": {"b": {"uuid": "b", "title": "Test"}},
        "schematics": {"s": {"uuid": "s", "board": "b", "name": "Sheet"}},
        "sheets": {"p": {"uuid": "p", "schematic_uuid": "s", "title": "Main"}},
    }
    manifest.write_text(compact({"profile": profile}))
    lines = []

    def write(kind, identifier, **body):
        lines.append(
            compact({"type": kind, "id": identifier}) + "||" + compact(body) + "|"
        )

    write("DOCHEAD", "head", docType="SCH", uuid="s")
    write("DOCHEAD", "head", docType="SCH_PAGE", uuid="p")
    for i, uid in enumerate(("U1", "U2", "frame")):
        write("COMPONENT", uid, x=10 * i, y=0, partId="part", rotation=0)
        attrs = {
            "Symbol": "part",
            "Designator": uid,
            "Unique ID": f"id{i}",
            "Value": "10k",
        }
        if uid == "frame":
            attrs = {"Symbol": "frame", "Title": "Test", "@Build": "0"}
        for k, v in attrs.items():
            write("ATTR", uid + k, key=k, value=v, parentId=uid, valueVisible=True)
    write("WIRE", "link")
    write("LINE", "line", lineGroup="link", startX=0, startY=0, endX=10, endY=0)
    write("DOCHEAD", "head", docType="SYMBOL", uuid="part")
    write("META", "meta", docType=2)
    write("PART", "part")
    write("PIN", "pin", x=0, y=0, partId="part")
    write("ATTR", "pin_no", parentId="pin", key="Pin Number", value="1")
    write("DOCHEAD", "head", docType="SYMBOL", uuid="frame")
    write("META", "meta", docType=20)
    write("PART", "part")
    (root / "sheet.esch2").write_text("\n".join(lines))
    return Project.read(manifest)


def test_saved_graph_and_source_conflicts(command, project, tmp_path):
    target = tmp_path / "graph.json"
    graph = run(command, "sch", "graph", "--path", project.manifest, "--out", target)
    assert graph == json.loads(target.read_bytes()) == Schematic(project).graph()
    assert [p["ref"] for p in graph["groups"][0]["pins"]] == ["U1", "U2"]
    error = run(command, "sch", "graph", project.manifest, "--out", target, status=1)
    assert error["error"]["code"] == "FILESYSTEM_ERROR"
    report = tmp_path / "report.json"
    report.write_text(compact({"report": {"project_sha256": "wrong"}}))
    run(
        command,
        "sch",
        "graph",
        project.manifest,
        "--against",
        report,
        "--out",
        tmp_path / "invalid",
        status=1,
    )
    assert not (tmp_path / "invalid").exists()


def test_property_preview_and_rejections(command, project, tmp_path):
    args = (
        "sch",
        "props",
        project.manifest,
        "--refs",
        "U1,U2",
        "--instance",
        "s_$p",
        "--hide",
        "Value",
    )
    plan = run(
        command, *args, "--dry-run", "--expected", "Value=10k", "--set", "Value=22k"
    )
    assert plan["baseline"] == project.digest
    assert [a["owner"]["id"] for a in plan["actions"]] == ["U1", "U2"]
    assert all(
        a["set"] == {"value": "22k", "valueVisible": False} for a in plan["actions"]
    )
    for extra in [
        ("--show", "Value"),
        ("--set", "Symbol=bad"),
        ("--digest", "old"),
        ("--expected", "Value=1k"),
        ("--refs", "missing"),
    ]:
        assert (
            run(command, *args, *extra, status=1)["error"]["code"] == "INVALID_PROJECT"
        )
    run(command, *args, "--apply", tmp_path / "copy", status=2)
    assert not (tmp_path / "copy").exists()
    assert Project.read(project.manifest).digest == project.digest


def test_template_creation_and_variables(command, project, tmp_path):
    args = (
        "project",
        "create",
        "--template",
        project.manifest,
        "--digest",
        project.digest,
        "--directory",
        tmp_path,
        "--name",
        "Copy",
        "--text-var",
        "Build=1",
        "--company",
        "Lab",
    )
    created = run(command, *args)
    assert created["native_reopen"] is False
    target = Path(created["path"])
    assert target == tmp_path / "Copy" / "Copy.eprj3"
    assert json.loads(target.read_bytes())["name"] == "Copy"
    result = run(command, "project", "vars", "--path", target)
    defs = result["instances"][0]["definitions"]
    assert defs["@Build"]["value"] == "1"
    assert defs["CompanyName"]["value"] == "Lab"
    assert defs["@Project Name"]["value"] == "Copy"
    preview = run(
        command, "project", "vars", target, "--set", "Build=2", "--title", "title=Next"
    )
    assert len(preview["actions"]) == 2
    run(command, *args, status=1)
    assert Project.read(target).digest == result["baseline"]
    assert Project.read(project.manifest).digest == project.digest
