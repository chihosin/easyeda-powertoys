"""Saved project to assembly rows without an editor or routing job."""

import pytest
from easyeda_powertoys import Project
from easyeda_powertoys.assembly import (
    apply_variant,
    bom_rows,
    placement_rows,
    read_assembly,
)
from test_pcb import board, row


def saved(tmp_path):
    project = board(tmp_path / "seed")
    path = project.manifest.parent / "b.epcb2"
    data = path.read_text().splitlines(keepends=True)
    data.insert(1, row("META", None, title="Offset"))
    data.append(row("ATTR", "s", parentId="o", key="Supplier Part", value="C123"))
    path.write_text("".join(data))
    return Project.read(project.manifest)


def test_bottom_center_pin_extrema_in_mils(tmp_path):
    parts = read_assembly(saved(tmp_path))
    (row,) = placement_rows(parts, units="mils")
    assert row["Layer"] == "Bottom" and row["Rotation"] == 90
    assert (row["Ref X"], row["Ref Y"]) == (-300, 680)
    assert (row["Mid X"], row["Mid Y"]) == (-270, 665)
    assert row["Fit"] == "manual"
    assert placement_rows(parts, jlc=True) == []
    assert bom_rows(parts, jlc=True)[0]["JLCPCB Part #"] == "C123"
    variant = {"name": "alt", "parts": {"U1": {"fit": "dnp", "lcsc": "C123"}}}
    disabled = apply_variant(parts, variant)
    assert placement_rows(disabled) == [] and bom_rows(disabled) == []
    assert bom_rows(disabled, include_dnp=True)[0]["Fit"] == "dnp"
    assert bom_rows(parts)[0]["Fit"] == "manual"


@pytest.mark.parametrize(
    "decisions",
    [
        {},
        {"U1": {"fit": "smt"}},
        {"U1": {"fit": "manual", "lcsc": "C124"}},
        {"U1": {"fit": "fit"}},
        {"U1": {"fit": "manual", "quantity": 2}},
    ],
)
def test_reject_stale_or_conflicting_variant(tmp_path, decisions):
    with pytest.raises(ValueError):
        apply_variant(read_assembly(saved(tmp_path)), {"name": "x", "parts": decisions})


def test_reject_duplicate_reference(tmp_path):
    project = board(
        tmp_path / "src",
        row("COMPONENT", "other", layerId=1, x=0, y=0, angle=0),
        row("ATTR", "ref", parentId="other", key="Designator", value="u1"),
    )
    with pytest.raises(ValueError, match="ambiguous"):
        read_assembly(project)


def test_schematic_part_without_pins_retains_footprint_mount(tmp_path):
    from easyeda_powertoys.eprj3 import compact
    from test_schematic import component, doc, line, symbol

    path = tmp_path / "seed.eprj3"
    path.write_text(
        compact(
            {
                "profile": {
                    "boards": {"B": {"uuid": "B", "title": "Board"}},
                    "schematics": {"S": {"uuid": "S", "board": "B"}},
                    "sheets": {"P": {"uuid": "P", "schematic_uuid": "S"}},
                }
            }
        )
    )
    (tmp_path / "a.esch2").write_text(
        doc("SCH", "S")
        + doc("SCH_PAGE", "P")
        + component(
            "d", 0, "symbol", Designator="D1", Footprint="fp", **{"Unique ID": "a"}
        )
        + symbol("symbol", 2, [])
        + doc("FOOTPRINT", "fp")
        + line("META", "meta", title="Test")
        + line("PAD", "p", layerId=1, centerX=0, centerY=0, num="1")
    )
    (part,) = read_assembly(Project.read(path), source="schematic")
    assert part.fit == "smt" and part.ref == "D1" and part.placement is None
