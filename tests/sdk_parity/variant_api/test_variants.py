"""Assembly plans apply to complete saved boards without rewriting their sources."""

from pathlib import Path
from runpy import run_path
from types import SimpleNamespace

import pytest
from easyeda_powertoys import (
    EasyEDADesign,
    Footprint,
    Property,
    SchSheetProperty,
    SchSymbol,
    SchSymbolInstance,
    StaleDesignError,
)
from easyeda_powertoys.eprj3 import compact
from easyeda_powertoys.variants import (
    AssemblyComponent,
    EffectiveFootprintProperties,
    EffectiveSymbolProperties,
    VariantOverride,
    assemble,
    collect_footprint_overrides,
    collect_symbol_overrides,
    resolve_footprint,
    resolve_symbol,
)

helpers = run_path(str(Path(__file__).parents[2] / "test_schematic.py"))
line, doc, attr, component, symbol = (
    helpers[k] for k in ("line", "doc", "attr", "component", "symbol")
)


def fixture(folder, *, physical="uid", fit="no", bom="yes"):
    folder.mkdir()
    path = folder / "test.eprj3"
    path.write_text(
        compact(
            {
                "profile": {
                    "boards": {"B": {"uuid": "B", "title": "Test"}},
                    "pcbs": {"P": {"uuid": "P", "board": "B"}},
                    "schematics": {"S": {"uuid": "S", "board": "B"}},
                    "sheets": {"Q": {"uuid": "Q", "schematic_uuid": "S"}},
                }
            }
        )
    )
    (folder / "s.esch2").write_text(
        doc("SCH", "S")
        + doc("SCH_PAGE", "Q")
        + component(
            "r",
            0,
            "symbol",
            Designator="R1",
            Footprint="fp",
            Value="10k",
            DNP=fit,
            **{"Unique ID": "uid", "Supplier Part": "C123", "Add into BOM": bom},
        )
        + symbol("symbol", 2, [])
    )
    (folder / "p.epcb2").write_text(
        doc("PCB", "P")
        + line("CANVAS", "CANVAS", originX=0, originY=0)
        + line(
            "COMPONENT",
            "f",
            x=0,
            y=0,
            angle=90,
            layerId=2,
            locked=True,
            attrs={"Unique ID": physical},
        )
        + attr("f", "Designator", "R1")
        + attr("f", "Footprint", "fp")
        + attr("f", "DNP", fit)
        + attr("f", "Add into BOM", bom)
        + attr("f", "Supplier Part", "C123")
        + attr("f", "Unique ID", physical)
        + line("PAD_NET", compact(["PAD_NET", "f", "1", "p"]), padNet="")
        + doc("FOOTPRINT", "fp")
        + line("META", "meta", title="Test")
        + line("PAD", "p", layerId=1, centerX=0, centerY=0, num="1")
    )
    return EasyEDADesign.from_file(path)


def plan(fit="dnp", lcsc="C123"):
    return {"name": "factory", "parts": {"R1": {"fit": fit, "lcsc": lcsc}}}


def test_standalone_components_and_per_instance_fields():
    sym = SchSymbol(
        "lib",
        properties=[
            SchSheetProperty("Reference", "R?"),
            SchSheetProperty("Value", "1k"),
        ],
        instances=[
            SchSymbolInstance("demo", "/a", "R1"),
            SchSymbolInstance("demo", "/b", "R2"),
        ],
    )
    sym.set_variant_override(
        "v", instance_path="/b", fields={"Value": "2k"}, dnp=True, in_bom=False
    )
    assert resolve_symbol(sym, None, "/a").reference == "R1"
    assert resolve_symbol(sym, "v", "/b") == EffectiveSymbolProperties(
        "R2",
        "lib",
        "2k",
        True,
        False,
        False,
        True,
        True,
        {"Reference": "R?", "Value": "2k"},
    )
    (ov,) = collect_symbol_overrides(SimpleNamespace(symbols=[sym]))
    assert ov == VariantOverride("R?", "v", True, in_bom=False, fields={"Value": "2k"})
    fp = Footprint("lib", properties=[Property("Reference", "R2")])
    fp.set_variant_override(
        "v", dnp=False, exclude_from_bom=True, fields={"Value": "3k"}
    )
    result = resolve_footprint(fp, "v")
    assert result == EffectiveFootprintProperties(
        "R2", "lib", False, True, False, {"Reference": "R2", "Value": "3k"}
    )
    (ov,) = collect_footprint_overrides(
        SimpleNamespace(footprints=[fp]), variant_name="v"
    )
    assert ov.reference == "R2" and ov.exclude_from_bom
    assert "Value" not in resolve_footprint(fp, None).fields
    assert (
        AssemblyComponent("R2", None, result, False, False, True, True).reference
        == "R2"
    )


@pytest.mark.parametrize("fit", ["yes", "no"])
@pytest.mark.parametrize("bom", ["yes", "no"])
def test_saved_flags_do_not_imply_each_other(tmp_path, fit, bom):
    d = fixture(tmp_path / "source", fit=fit, bom=bom)
    (row,) = assemble(d.top_schematic, d.pcb)
    assert row.reference == row.symbol.reference == row.footprint.reference == "R1"
    assert row.effective_dnp == (fit == "yes")
    assert row.effective_in_bom == (bom == "yes")
    assert row.effective_on_board and row.effective_in_pos_files
    assert row.bom == d.constraints()["R1"].bom
    assert row.placement == d.constraints()["R1"].placement
    assert assemble(None, d.pcb)[0].symbol is None
    assert assemble(d.top_schematic)[0].footprint is None


def test_plan_requires_complete_exact_identity_and_preserves_source(tmp_path):
    d = fixture(tmp_path / "source")
    (prior,) = assemble(d.top_schematic, d.pcb)
    (case,) = assemble(d.top_schematic, d.pcb, "factory", variant=plan())
    assert case.effective_dnp and not case.placement and not case.bom
    assert prior.placement and prior.bom
    assert assemble(d.top_schematic, d.pcb) == [prior]
    manual = assemble(None, d.pcb, variant=plan("manual"))[0]
    assert manual.fitted and manual.bom and not manual.placement
    assert not d.constraints()["R1"].movable
    for bad in [
        None,
        plan(lcsc="C124"),
        {"name": "wrong", "parts": plan()["parts"]},
        {"name": "factory", "parts": {}},
    ]:
        with pytest.raises(ValueError):
            assemble(d.top_schematic, d.pcb, "factory", variant=bad)
    with pytest.raises(ValueError):
        resolve_footprint(d.pcb.footprints[0], "unknown")
    with pytest.raises(ValueError):
        resolve_symbol(d.top_schematic.symbols[0], "unknown")


def test_wrong_component_or_project_and_stale_snapshot(tmp_path):
    d = fixture(tmp_path / "one")
    other = fixture(tmp_path / "two", physical="different")
    with pytest.raises(ValueError):
        assemble(d.top_schematic, other.pcb)
    with pytest.raises(ValueError):
        assemble(other.top_schematic, other.pcb)
    d.project_path.write_text("{}")
    with pytest.raises(StaleDesignError):
        assemble(d.top_schematic, d.pcb)


def test_standalone_resolution_joins_units_and_rejects_unknown_variants():
    from easyeda_powertoys import EasyEDASchematic
    from easyeda_powertoys import assemble as public_assemble

    sch = EasyEDASchematic()
    props = [SchSheetProperty("Reference", "R1")]
    sch.symbols.extend([SchSymbol("unit", properties=props, unit=i) for i in (1, 2)])
    (part,) = public_assemble(sch)
    assert part.reference == "R1" and part.footprint is None
    with pytest.raises(ValueError):
        public_assemble(sch, variant_name="unknown")


def test_changed_pcb_reference_on_same_unique_id_is_not_a_second_part(tmp_path):
    d = fixture(tmp_path / "src")
    file = d.pcb_path
    file.write_text(file.read_text().replace('"value":"R1"', '"value":"R2"'))
    changed = EasyEDADesign.from_file(d.project_path)
    with pytest.raises(ValueError, match="identity"):
        assemble(changed.top_schematic, changed.pcb)


def test_same_title_cannot_hide_a_different_embedded_definition(tmp_path):
    d = fixture(tmp_path / "src")
    file = tmp_path / "src" / "s.esch2"
    file.write_text(
        file.read_text().replace('"value":"fp"', '"value":"other"')
        + doc("FOOTPRINT", "other")
        + line("META", "meta", title="Test")
        + line("PAD", "p", layerId=1, centerX=0, centerY=0, num="1")
    )
    changed = EasyEDADesign.from_file(d.project_path)
    with pytest.raises(ValueError, match="footprint"):
        assemble(changed.top_schematic, changed.pcb)


def test_reused_symbol_view_uses_the_selected_occurrence_value(tmp_path):
    d = EasyEDADesign.from_file(helpers["fixture"](tmp_path))
    resolved = [
        resolve_symbol(sym, None, path, schematic=sheet)
        for sym, path, sheet in d.top_schematic.walk_symbols()
    ]
    assert [r.value for r in resolved] == ["A1", "B1"]
    sym = d.schematics[1].symbols[0]
    assert [
        resolve_symbol(sym, None, i.sheet_path_uuids).value
        for i in d.schematic_instances()
        if not i.is_top_level
    ] == ["A1", "B1"]
    with pytest.raises(ValueError):
        resolve_symbol(sym, None, "/bad/path")
