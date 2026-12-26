"""Portable multipage review regression, through the installed public CLI."""

import base64
import hashlib
import json
from zipfile import ZipFile

import pytest
from easyeda_cruncher.design import MANIFEST, verify_design
from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import compact
from easyeda_powertoys.library import load_bundle
from test_cli import run


def seed(tmp_path, *, silk=None):
    root = tmp_path / "archive-seed"
    root.mkdir()
    manifest = root / "Seed.eprj3"
    profile = {
        "boards": {"b": {"uuid": "b", "title": "Prototype"}},
        "pcbs": {"pcb": {"uuid": "pcb", "board": "b"}},
        "schematics": {"s": {"uuid": "s", "board": "b", "name": "Main"}},
        "sheets": {
            k: {"uuid": k, "title": "Shared", "schematic_uuid": "s"} for k in ("a", "z")
        },
    }
    manifest.write_text(compact({"profile": profile}))
    lines = []

    def row(kind, identifier, **data):
        lines.append(compact({"type": kind, "id": identifier}) + "||" + compact(data) + "|")

    def head(kind, uid):
        row("DOCHEAD", "head", docType=kind, uuid=uid)

    def attr(owner, key, value, **fields):
        row("ATTR", owner + key, parentId=owner, key=key, value=value, **fields)

    head("SCH", "s")
    for uid, ref in [("a", "D1"), ("z", "D2")]:
        head("SCH_PAGE", uid)
        row("META", "meta", title="Shared")
        row(
            "COMPONENT",
            "x",
            x=20,
            y=-10,
            rotation=90,
            isMirror=True,
            partId="part",
            yAxisDirection="up",
        )
        for key, value in [
            ("Symbol", "sym"),
            ("Unique ID", uid),
            ("Footprint", "fp"),
            ("Device", "dev"),
        ]:
            attr("x", key, value)
        attr("x", "Designator", ref, x=25, y=-20, valueVisible=True)
        row("TEXT", "note", x=0, y=-5, value="Text Ω <A> & ${Page Name}", rotation=90)
        attr("x-pin", "NO_CONNECT", "yes")
    head("SYMBOL", "sym")
    row("META", "meta", docType=2, title="Diode")
    row("PART", "part", title="Part")
    row(
        "PIN", "pin", x=5, y=0, length=3, rotation=0, partId="part", yAxisDirection="up"
    )
    attr("pin", "Pin Number", "1")
    head("DEVICE", "dev")
    row(
        "META",
        "meta",
        title="Device",
        attributes={"3D Model": "missing.step", "Footprint": "fp", "Symbol": "sym"},
    )
    head("FOOTPRINT", "fp")
    row("META", "meta", title="Footprint")
    row("LAYER", compact(["LAYER", 1]), layerType="TOP", use=True)
    for i in (1, 2):
        row(
            "PAD",
            f"p{i}",
            num="1",
            layerId=1,
            centerX=10 * i,
            centerY=0,
            padAngle=0,
            plated=True,
            defaultPad={"padType": "RECT", "width": 5, "height": 10},
            hole=None,
            specialPad=[],
        )
    head("BLOB", "BLOB")
    row(
        "BLOB",
        "blob",
        filename="../escape",
        content="data:application/octet-stream;base64,"
        + base64.b64encode(b"data").decode(),
    )
    (root / "sheet.esch2").write_text("\n".join(lines))
    lines.clear()
    head("PCB", "pcb")
    row("CANVAS", "CANVAS", originX=10, originY=5)
    for n, ty in [(1, "TOP"), (2, "BOTTOM"), (11, "OUTLINE")]:
        row(
            "LAYER",
            compact(["LAYER", n]),
            layerType=ty,
            layerName=ty,
            use=True,
            locked=False,
        )
    row("POLY", "edge", layerId=11, path=["R", 0, 100, 200, 200, 0, 0], width=1)
    if silk:
        row("LAYER", compact(["LAYER", 4]), layerType="BOT_SILK", use=True)
        row("POLY", "silk", layerId=4, path=silk, width=1)
    for n, uid in enumerate(("a", "z"), 1):
        row(
            "COMPONENT",
            uid,
            x=40 * n,
            y=10,
            layerId=n,
            angle=0,
            locked=False,
            attrs={"Unique ID": uid},
        )
        attr(uid, "Footprint", "fp")
        attr(uid, "Designator", f"D{n}")
        for idx in (1, 2):
            row("PAD_NET", compact(["PAD_NET", uid, "1", f"p{idx}"]), padNet="")
    (root / "pcb.epcb2").write_text("\n".join(lines))
    return manifest


def test_rotated_bottom_silk_review(command, tmp_path):
    manifest = seed(tmp_path, silk=["R", 100, 200, 60, 30, 180, 0])
    before = Project.read(manifest).digest
    dest = tmp_path / "review"
    run(command, "design", manifest, "-o", dest)
    files = {
        p.relative_to(dest).as_posix(): p.read_bytes()
        for p in dest.rglob("*")
        if p.is_file()
    }
    assert len(verify_design(files)["sheets"]) == 2
    assert Project.read(manifest).digest == before


def test_installed_review_zip(command, tmp_path):
    manifest = seed(tmp_path)
    before = Project.read(manifest).digest
    plan = tmp_path / "plan.json"
    plan.write_text(
        compact({"name": "test", "parts": {"D1": {"fit": "dnp"}, "D2": {"fit": "smt"}}})
    )
    target = tmp_path / "portable.zip"
    args = [
        "dr",
        manifest,
        "--plan",
        plan,
        "--variant",
        "test",
        "--include-source-docs",
        "--no-indexes",
        "-o",
        target,
    ]
    result = json.loads(run(command, *args))
    assert result["sha256"] == before
    with ZipFile(target) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
        archive.extractall(tmp_path / "elsewhere")
    assert not any(str(tmp_path).encode() in data for data in files.values())
    assert not any(".." in name for name in files)
    assert "indexes" not in json.loads(files["source_documents/design.json"])
    assert (
        Project.read(tmp_path / "elsewhere/source_documents/project/Seed.eprj3").digest
        == before
    )
    review = verify_design(files)
    assert [sheet["instance"] for sheet in review["sheets"]] == ["s_$a", "s_$z"]
    assert json.loads(files["notes.json"])[0]["text"] == "Text Ω <A> & Shared"
    assert b"&lt;A&gt;" in files["schematics/1.svg"]
    summary = json.loads(files["review_summary.json"])
    assert summary["components"][0]["fit"] == "dnp"
    assert [p["pnp_row"] for p in summary["components"]] == [None, 2]
    assert [p["bom_row"] for p in summary["components"]] == [2, 3]
    assert [len(n["pins"][0]["pads"]) for n in summary["networks"]] == [2, 2]
    assert {pad["layer"] for pad in summary["networks"][1]["pins"][0]["pads"]} == {
        "BOTTOM"
    }
    assert json.loads(files["design_review_report.json"])["models"] == [
        {"device": "dev", "status": "missing"}
    ]
    existing = target.read_bytes()
    run(command, *args, status=1)
    assert target.read_bytes() == existing
    for opt in ["--variant", "--board"]:
        dest = tmp_path / "bad.zip"
        run(command, "design-review", manifest, opt, "bad", "-o", dest, status=1)
        assert not dest.exists()
    run(command, "design", manifest, "-o", manifest.parent / "unsafe", status=1)
    assert Project.read(manifest).digest == before


def test_invalid_manifest_link_or_coordinate(command, tmp_path):
    p = seed(tmp_path)
    dest = tmp_path / "review"
    run(command, "design", p, "-o", dest)
    files = {
        m.relative_to(dest).as_posix(): m.read_bytes()
        for m in dest.rglob("*")
        if m.is_file()
    }
    assert "source_documents/design.json" not in files
    with pytest.raises(ValueError, match="Stale"):
        verify_design({**files, "index.html": b"<html/>"})
    for name, old, new, match in [
        ("index.html", b"schematics/1.svg", b"bad.svg", "Broken link"),
        ("schematics/1.svg", b'cx="20.00000000"', b'cx="21.00000000"', "Misplaced"),
    ]:
        corrupt = files[name].replace(old, new)
        index = json.loads(files[MANIFEST])
        index["files"][name] = hashlib.sha256(corrupt).hexdigest()
        with pytest.raises(ValueError, match=match):
            verify_design({**files, name: corrupt, MANIFEST: compact(index).encode()})


def test_megamaid_copies_library_blobs_and_models(command, tmp_path):
    manifest = seed(tmp_path)
    (manifest.parent / "a.step").write_bytes(b"local asset")
    dest = tmp_path / "mega"
    run(
        command,
        "megamaid",
        manifest,
        "-o",
        dest,
        "--include-asset-scan",
        "--all-embedded-models",
    )
    assert len(load_bundle(dest / "library")["assets"]) == 4
    assert next((dest / "models").iterdir()).read_bytes() == b"local asset"
    assert next((dest / "embedded_assets").iterdir()).read_bytes() == b"data"
    assert not (tmp_path / "escape").exists()
    assert (
        json.loads((dest / "library_extraction.json").read_text())["issues"][0]["code"]
        == "MISSING_MODEL"
    )
    sheet = manifest.parent / "sheet.esch2"
    sheet.write_bytes(sheet.read_bytes().replace(b"ZGF0YQ==", b"!!!"))
    invalid = tmp_path / "bad"
    run(command, "megamaid", manifest, "-o", invalid, status=1)
    assert not invalid.exists()
