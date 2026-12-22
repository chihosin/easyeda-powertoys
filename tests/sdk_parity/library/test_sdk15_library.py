"""Saved definitions, placement scope and exact-revision replay."""

import json
from pathlib import Path
from runpy import run_path

import pytest
from easyeda_powertoys import AmbiguousLookupError, Project
from easyeda_powertoys.easyeda_library import (
    EasyEDAFootprint,
    EasyEDALibrary,
    EasyEDASymbolLib,
)
from easyeda_powertoys.eprj3 import compact
from easyeda_powertoys.library import load_bundle

fixture = run_path(str(Path(__file__).parents[2] / "test_library.py"))
record = fixture["record"]


def head(kind, uid):
    return record("DOCHEAD", "head", docType=kind, uuid=uid, version="v1")


def field(owner, key, value):
    return record("ATTR", owner + key, parentId=owner, key=key, value=value)


def project(root, *, duplicate=False):
    root.mkdir()
    manifest = root / "local.eprj3"
    profile = {
        "boards": {"b": {"title": "Demo", "uuid": "b"}},
        "pcbs": {"pcb": {"uuid": "pcb", "board": "b"}},
        "schematics": {"sch": {"uuid": "sch", "board": "b"}},
        "sheets": {key: {"uuid": key, "schematic_uuid": "sch"} for key in ["a", "b"]},
    }
    manifest.write_text(compact({"profile": profile}))
    (root / "config.ecfg").write_text(head("SCH", "sch"))
    (root / "pcb").mkdir()
    fp = head("FOOTPRINT", "fp") + record("META", "META", title="Hole", source="drill")
    fp += record(
        "PAD",
        "hole",
        num="",
        locked=False,
        layerId=12,
        centerX=10,
        centerY=20,
        padAngle=0,
        relativeAngle=0,
        specialPad=[],
        plated=False,
        padOffsetX=0,
        padOffsetY=0,
        hole={"holeType": "ROUND", "width": 40, "height": 40},
        defaultPad={"padType": "ELLIPSE", "width": 40, "height": 40},
        topSolderExpansion=1,
        bottomSolderExpansion=1,
    )
    symbol = head("SYMBOL", "s") + record(
        "META", "META", title="Symbol", source="part", docType=2
    )
    symbol += record("PART", "A", title="A") + record(
        "PIN",
        "pin",
        partId="A",
        x=3,
        y=-4,
        display=False,
        length=10,
        rotation=90,
        pinShape="NONE",
        yAxisDirection="up",
    )
    symbol += (
        field("pin", "Pin Number", "1")
        + field("pin", "Pin Name", "Data")
        + field("pin", "Pin Type", "IN")
    )
    dev = head("DEVICE", "d") + record(
        "META",
        "META",
        title="Device",
        source="dev",
        attributes={"Symbol": "s", "Footprint": "fp"},
    )
    text = fp + symbol + dev
    if duplicate:
        text += fp.replace('"uuid":"fp"', '"uuid":"second"').replace(
            '"source":"drill"', '"source":"alt"'
        )
        text += symbol.replace('"uuid":"s"', '"uuid":"other"').replace(
            '"source":"part"', '"source":"alt"'
        )
    text += head("PCB", "pcb")
    for key, ref in (("a", "H1"), ("b", "H2")):
        text += record("COMPONENT", key, layerId=1, x=10, y=20, angle=0, locked=False)
        text += (
            field(key, "Footprint", "fp")
            + field(key, "Designator", ref)
            + field(key, "Device", "d")
        )
        page = (
            head("SCH_PAGE", key)
            + record("COMPONENT", "h", partId="A", attrs={})
            + field("h", "Symbol", "s")
            + field("h", "Device", "d")
            + field("h", "Designator", ref)
        )
        (root / (key + ".esch2")).write_text(fp + page)
    (root / "pcb" / "board.epcb2").write_text(text)
    return Project.read(manifest)


def test_get_symbol_and_library_local_objects(tmp_path):
    p = project(tmp_path / "source")
    lib = EasyEDALibrary(p)
    symbols = lib.symbol_lib
    assert isinstance(symbols, EasyEDASymbolLib)
    assert EasyEDASymbolLib.from_file(p.manifest).symbol_names() == ["Symbol"]
    assert len(symbols) == 1 and symbols.symbol_names() == ["Symbol"]
    assert "Symbol" in symbols and "unknown" not in symbols
    assert symbols.get_symbol("unknown") is None
    with pytest.raises(KeyError):
        symbols["none"]
    (symbol,) = symbols
    assert symbols["Symbol"] is symbols[0] is symbol is lib.symbol("s", revision="v1")
    assert symbol.unit_count == 1
    (pin,) = symbol.get_all_pins()
    assert pin.name == "Data" and pin.number == "1" and pin.hide and pin.part_id == "A"
    assert (pin.at_x, pin.at_y, pin.length, pin.at_angle) == pytest.approx(
        (0.762, 1.016, 2.54, 90)
    )
    assert pin.source.record_id == "pin" and pin.source.document_uuid == "s"
    (fp,) = lib.footprints
    assert lib.footprint("fp", revision="v1") is lib.get_footprint("Hole") is fp
    assert fp.name == "Hole" and fp.identity == "drill" and len(fp.copies) == 3
    assert lib.get_footprint("unknown") is None
    assert EasyEDAFootprint.from_file(p.manifest).uuid == "fp"
    (pad,) = fp.pads
    assert (pad.at_x, pad.at_y, pad.drill) == pytest.approx((0.254, -0.508, 1.016))
    assert (
        pad.source.document_uuid == "fp"
        and not pad.source.instance_path
        and not pad.plated
    )
    with pytest.raises(ValueError, match="revision"):
        lib.footprint("fp", revision="forged")
    assert lib.footprint("absent") is None


def test_equal_titles_never_select_an_arbitrary_definition(tmp_path):
    lib = EasyEDALibrary(project(tmp_path / "source", duplicate=True))
    assert len(lib.symbol_lib) == 2
    with pytest.raises(AmbiguousLookupError) as error:
        lib.symbol_lib["Symbol"]
    assert len(error.value.sources) == 2
    with pytest.raises(AmbiguousLookupError):
        lib.get_footprint("Hole")
    assert lib.footprint("second").identity == "alt"


def test_process_change_requires_all_occurrences_and_preserves_snapshot(tmp_path):
    p = project(tmp_path / "source")
    fp = EasyEDALibrary(p).footprint("fp")
    assert sorted((u.kind, u.designator, u.binding) for u in fp.users) == [
        ("PCB", "H1", "explicit"),
        ("PCB", "H2", "explicit"),
        ("SCH_PAGE", "H1", "device"),
        ("SCH_PAGE", "H2", "device"),
    ]
    assert {u.source.instance_path for u in fp.users if u.kind == "SCH_PAGE"} == {
        "sch_$a",
        "sch_$b",
    }
    kwargs = {"local_id": "hole", "expected_digest": p.digest, "mask": 0.05}
    with pytest.raises(ValueError, match="users"):
        fp.edit_pad("", users=fp.users[:-1], **kwargs)
    with pytest.raises(ValueError, match="local_id"):
        fp.edit_pad("", users=fp.users, expected_digest=p.digest, mask=0.05)
    with pytest.raises(ValueError, match="Stale"):
        fp.edit_pad(
            "", users=fp.users, local_id="hole", expected_digest="old", mask=0.05
        )
    with pytest.raises(ValueError, match="mask"):
        fp.edit_pad("", users=fp.users, size=(1, 2), **kwargs)
    edit = fp.edit_pad("", users=fp.users, **kwargs)
    preview = edit.preview()
    assert preview["changed"] == ["H1", "H2"] and len(preview["users"]) == 4
    assert preview["local_id"] == "hole"
    assert preview["after"]["topSolderExpansion"] == pytest.approx(0.05 / 0.0254)
    assert preview["before"]["hole"] == preview["after"]["hole"]
    assert p.documents["fp"][0].of("PAD")[0].body["topSolderExpansion"] == 1
    with pytest.raises(ValueError):
        edit.write_copy(p.manifest.parent, client=None)
    assert Project.read(p.manifest).digest == p.digest


def test_bundle_replay_and_manifest_integrity(tmp_path):
    p = fixture["project"](tmp_path / "one", "a")
    lib = EasyEDALibrary(p)
    bundle = tmp_path / "bundle"
    assert lib.extract(bundle)["created"] == 3
    bundle = bundle.rename(tmp_path / "moved")
    q = fixture["project"](tmp_path / "two", "b")
    plan = EasyEDALibrary(q).relink(bundle, expected_digest=q.digest)
    assert len(plan.preview()["actions"]) == 3 and list(plan.updates()) == ["a.epcb2"]
    data = load_bundle(bundle)
    data["assets"][0]["title"] = "forged"
    (bundle / "library.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match="identity"):
        load_bundle(bundle)


def test_symbol_parts_and_local_bounds(tmp_path):
    lib = EasyEDALibrary(project(tmp_path / "source"))
    symbol = lib.symbol("s")
    part = symbol.get_subsymbol()
    assert part.unit == 1 and part.style == 0 and part.unit_name == "A"
    assert list(part.pins) == symbol.get_all_pins()
    assert (
        symbol.get_subsymbol(unit=2) is None and symbol.get_subsymbol(style=1) is None
    )
    fp = lib.footprint("fp")
    assert fp.objects[0] is fp.pads[0] and fp.get_bounds().is_valid()


def test_preview_is_detached_and_invalid_shapes_do_not_edit(tmp_path):
    p = project(tmp_path / "source")
    fp = EasyEDALibrary(p).footprint("fp")
    edit = fp.edit_pad(
        "", users=fp.users, expected_digest=p.digest, local_id="hole", mask=0.04
    )
    edit.preview()["before"]["hole"]["height"] = 99
    assert p.documents["fp"][0].of("PAD")[0].body["hole"]["height"] == 40
    for file in p.streams:
        path = p.manifest.parent / file
        path.write_bytes(
            path.read_bytes().replace(b'"padType":"ELLIPSE"', b'"padType":"FUTURE"')
        )
    updated = Project.read(p.manifest)
    fp = EasyEDALibrary(updated).footprint("fp")
    with pytest.raises(ValueError, match="Unsupported"):
        fp.edit_pad(
            "",
            users=fp.users,
            expected_digest=updated.digest,
            local_id="hole",
            mask=0.04,
        )


def test_instance_binding_does_not_rewrite_device_default(tmp_path):
    p = project(tmp_path / "source", duplicate=True)
    file = p.manifest.parent / "a.esch2"
    file.write_bytes(file.read_bytes() + field("h", "Footprint", "second").encode())
    lib = EasyEDALibrary(Project.read(p.manifest))
    (override,) = lib.footprint("second").users
    assert (override.designator, override.kind, override.binding) == (
        "H1",
        "SCH_PAGE",
        "override",
    )
    assert len(lib.footprint("fp").users) == 3
    assert lib.docs["d"].of("META")[0].body["attributes"]["Footprint"] == "fp"
    with pytest.raises(ValueError, match="users"):
        lib.footprint("second").edit_pad(
            "",
            local_id="hole",
            users=[override],
            expected_digest=lib.project.digest,
            mask=0.05,
        )


def test_resource_binding_cannot_be_substituted_in_moved_bundle(tmp_path):
    p = fixture["project"](tmp_path / "one", "a", model="part.step")
    (p.manifest.parent / "part.step").write_bytes(b"test model")
    lib = EasyEDALibrary(Project.read(p.manifest))
    bundle = tmp_path / "library"
    lib.extract(bundle, include_models=True)
    data = load_bundle(bundle)
    data["models"][0]["model"] = "../outside.step"
    (bundle / "library.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Model"):
        load_bundle(bundle)


def test_malformed_embedded_revision_is_rejected(tmp_path):
    lib = EasyEDALibrary(fixture["project"](tmp_path / "seed", "x", rev=""))
    assert lib.health()["assets"]
    with pytest.raises(ValueError, match="revision"):
        lib.footprint("fx")
