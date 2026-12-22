"""Editing detached definitions, resolving real project owners and splitting symbols."""

from dataclasses import replace
from pathlib import Path
from runpy import run_path

import easyeda_powertoys as sdk
import pytest
from easyeda_powertoys.eprj3 import Stream, inventory
from easyeda_powertoys.library import load_bundle

fixture = run_path(str(Path(__file__).parents[1] / "library/test_sdk15_library.py"))


def test_detached_footprint_has_live_views_and_independent_edits():
    fp = sdk.EasyEDAFootprint()
    other = sdk.EasyEDAFootprint()
    assert fp.layer == "F.Cu" and not fp.locked and not fp.placed
    assert fp.users == fp.copies == ()
    view = fp.objects
    assert not fp.set_property_value("Reference", "U")
    assert fp.set_property_value("Reference", "U", create=True)
    ref = fp.get_property_object("Reference")
    assert fp.upsert_property("Reference", "D") is ref and fp.reference == "D"
    assert fp.set_property_value("Reference", "J") and ref.value == "J"
    line = sdk.FpLine(0, 0, 5, 1)
    zone = sdk.Zone(layers=["F.Cu"])
    assert fp.add_object(zone) is zone
    assert fp.add_object(line) is line
    assert list(view) == [ref, line, zone]
    assert list(fp.zones) == [zone]
    assert fp.get_bounds().max_x >= 5
    assert not fp.remove_object(replace(line))
    assert fp.remove_object(line) and not fp.remove_object(line)
    assert fp.remove_property("Reference") and not fp.remove_property("Reference")
    with pytest.raises(TypeError):
        fp.add_object(object())
    assert list(view) == [zone] and not other.objects
    assert other.reference is None and not other.zones


def with_region(root):
    manifest = fixture["project"](root).manifest
    region = fixture["record"](
        "REGION",
        "r",
        layerId=12,
        regionType="PROHIBIT",
        prohibitType=["VIA", "TRACK"],
        locked=True,
        path=[[0, 0, "L", 100, 0, 100, 50, 0, 50, 0, 0]],
    )
    for f in (root / "pcb/board.epcb2", *root.glob("*.esch2")):
        lines = f.read_text().splitlines(keepends=True)
        lines.insert(3, region)
        f.write_text("".join(lines))
    return manifest


def test_bound_footprint_preserves_keepout_and_rejects_edits(tmp_path):
    path = with_region(tmp_path / "source")
    before = inventory(path.parent)
    fp = sdk.EasyEDAFootprint.from_file(path)
    (zone,) = fp.zones
    assert zone.source.document_uuid == fp.uuid and zone.uuid == "r"
    assert zone.layer == "*.Cu" and zone.layers_plural and zone.locked
    assert zone.keepout.tracks == zone.keepout.vias == "not_allowed"
    assert zone.keepout.pads == "allowed"
    assert zone.polygons[0].points[2] == pytest.approx((2.54, -1.27))
    assert list(fp.objects) == [fp.pads[0], zone]
    for operation in (
        lambda: fp.remove_object(zone),
        lambda: fp.add_object(sdk.FpLine(0, 0, 1, 1)),
        lambda: fp.set_property_value("Value", "X", create=True),
        lambda: fp.remove_property("Value"),
        lambda: fp.upsert_property("Value", "X"),
    ):
        with pytest.raises(TypeError, match="transaction"):
            operation()
    with pytest.raises(ValueError):
        sdk.EasyEDAFootprint().add_object(fp.pads[0])
    assert list(fp.objects) == [fp.pads[0], zone]
    assert inventory(path.parent) == before


def test_merge_preserves_order_and_ambiguous_sources(tmp_path):
    one = fixture["project"](tmp_path / "first").manifest
    two = fixture["project"](tmp_path / "second").manifest
    symbols = sdk.EasyEDASymbolLib.from_files(iter([two, one]))
    assert symbols.symbol_names() == ["Symbol", "Symbol"]
    assert [s.source.path.parent.parent for s in symbols] == [two.parent, one.parent]
    with pytest.raises(sdk.AmbiguousLookupError) as e:
        symbols["Symbol"]
    assert len(e.value.sources) == 2
    with pytest.raises(TypeError, match="transaction"):
        symbols.remove_symbol("Symbol")
    assert len(sdk.EasyEDASymbolLib.from_directory(tmp_path)) == 2
    assert not sdk.EasyEDASymbolLib.from_directory(tmp_path, recursive=False)
    assert sdk.EasyEDASymbolLib(one)["Symbol"].revision == "v1"


def test_split_exports_one_verified_native_stream_per_symbol(tmp_path):
    p = fixture["project"](tmp_path / "source", duplicate=True)
    library = sdk.EasyEDASymbolLib.from_file(p.manifest)
    out = tmp_path / "split"
    assert library.split_to_directory(out) == 2
    report = load_bundle(out)
    assert report["project_sha256"] == p.digest
    assert {row["uuid"] for row in report["assets"]} == {"s", "other"}
    for row in report["assets"]:
        payload = (out / "objects" / row["sha256"]).read_bytes()
        assert list(Stream.parse(payload).active) == [row["uuid"]]
        source = p.streams["pcb/board.epcb2"]
        assert payload == b"".join(
            source.lines[a.line - 1] for a in source.atoms if a.uuid == row["uuid"]
        )
    assert library.split_to_directory(out) == 0
    with pytest.raises(ValueError):
        library.split_to_directory(out, overwrite=True)
    with pytest.raises(ValueError):
        library.split_to_directory(p.manifest.parent / "bad")
    assert inventory(p.manifest.parent) == p.files
    with pytest.raises(ValueError):
        sdk.EasyEDASymbolLib(symbols=[sdk.LibSymbol("X")]).split_to_directory(
            tmp_path / "other"
        )
    assert not (tmp_path / "other").exists()


def test_path_constructor_keeps_saved_ownership_and_requires_one_definition(tmp_path):
    path = fixture["project"](tmp_path / "one").manifest
    for f in (sdk.EasyEDAFootprint(path), sdk.EasyEDAFootprint(path=str(path))):
        assert f.uuid == "fp" and f.revision == "v1"
        assert len(f.copies) == 3 and len(f.users) == 4
        with pytest.raises(TypeError, match="transaction"):
            f.upsert_property("Value", "X")
    ambiguous = fixture["project"](tmp_path / "two", duplicate=True).manifest
    with pytest.raises(sdk.AmbiguousLookupError):
        sdk.EasyEDAFootprint(ambiguous)


def test_split_rejects_stale_source_and_preserves_tampered_existing_output(tmp_path):
    p = fixture["project"](tmp_path / "source")
    symbols = sdk.EasyEDASymbolLib.from_files([p.manifest])
    out = tmp_path / "bundle"
    assert symbols.split_to_directory(out) == 1
    (member,) = (out / "objects").iterdir()
    member.write_bytes(b"incorrect")
    with pytest.raises(ValueError):
        symbols.split_to_directory(out)
    assert member.read_bytes() == b"incorrect"
    (p.manifest.parent / "extra").write_text("changed")
    with pytest.raises(ValueError, match="Stale"):
        symbols.split_to_directory(tmp_path / "new")
    assert not (tmp_path / "new").exists()


def test_detached_footprint_renders_graphics_without_persisting(tmp_path):
    from xml.etree import ElementTree as ET

    fp = sdk.EasyEDAFootprint()
    line = sdk.FpLine(1, 0, 3, 2, layer="F.SilkS")
    fp.add_object(line)
    svg = ET.fromstring(fp.to_svg())
    assert len(svg) == 1 and svg[0].get("d") == "M1.0000 0.0000 L3.0000 2.0000"
    assert len(ET.fromstring(fp.to_svg(["B.SilkS"]))) == 0
    assert not list(tmp_path.iterdir())


def test_detached_attributes_and_graphic_collections_stay_live():
    fp = sdk.EasyEDAFootprint(name="local")
    lines = fp.fp_lines
    fp.attr.append("dnp")
    assert fp.is_dnp
    line = fp.add_object(sdk.FpLine(0, 0, 1, 2))
    assert list(lines) == [line]
    assert fp.remove_object(line) and not lines
    with pytest.raises(TypeError):
        fp.add_object(sdk.FootprintVariant("A"))


def test_unknown_keepout_rule_refused(tmp_path):
    path = with_region(tmp_path / "source")
    for f in (path.parent / "pcb/board.epcb2", *path.parent.glob("*.esch2")):
        f.write_text(f.read_text().replace('"VIA"', '"FUTURE"'))
    fp = sdk.EasyEDAFootprint(path)
    with pytest.raises(ValueError, match="region"):
        _ = fp.zones
