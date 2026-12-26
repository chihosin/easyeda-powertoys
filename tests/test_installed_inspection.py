"""Checks available without the repository's qualification tools."""

import json
import subprocess
import sys


def test_inspection_module_reports_missing_input(tmp_path):
    paths = [str(tmp_path / x) for x in ("absent.eprj3", "check.json", "films")]
    run = subprocess.run(
        [sys.executable, "-m", "easyeda_powertoys.inspection", *paths],
        capture_output=True,
        check=False,
        text=True,
    )
    assert run.returncode == 2, run.stderr
    result = json.loads(run.stdout)
    assert result["missing"] == ["project"]
    assert result["approval"] is None


def test_inspect_bundle_as_python(tmp_path):
    from easyeda_powertoys.inspection import inspect_design

    report = inspect_design(
        tmp_path / "missing.eprj3",
        tmp_path / "check",
        tmp_path / "films",
        minimum_gap_mm=0.15,
    )
    assert report["status"] == "incomplete"
    assert report["requests"]["minimum_gap_mm"] == 0.15
    assert report["missing"] == ["project"]
    assert report["approval"] is None


def test_saved_repour_input_path(tmp_path):
    from easyeda_powertoys.inspection import parse

    args = parse(["board", "check", "films", "--saved", str(tmp_path / "saved.json")])
    assert args.saved == tmp_path / "saved.json"


def test_invalid_python_scope_does_not_trigger_io(tmp_path):
    import pytest
    from easyeda_powertoys.inspection import inspect_design

    for options in (
        {"signals": "USB"},
        {"minimum_gap_mm": True},
        {"signals": [""], "reference_layers": {1: 2}, "reference_net": "GND"},
        {"pair": ["A.1"] * 3, "tolerance_mm": 1},
        {"pair": [None] * 4, "tolerance_mm": 1},
        {"reference_layers": {1: 1}, "signals": ["USB"], "reference_net": "GND"},
    ):
        with pytest.raises(ValueError):
            inspect_design(
                tmp_path / "p", tmp_path / "check", tmp_path / "films", **options
            )


def test_strict_artwork_is_explicit_for_two_layer_designs(tmp_path):
    from easyeda_powertoys.inspection import inspect_design, parse

    assert parse(["p", "check", "films", "--artwork"]).artwork
    result = inspect_design(
        tmp_path / "p", tmp_path / "check", tmp_path / "films", artwork=True
    )
    assert result["requests"]["artwork"] is True
    assert "artwork_sha256" not in result and result["status"] == "incomplete"


def test_variant_reconciles_manual_parts_paste_and_supplier_without_editing():
    from copy import deepcopy

    import pytest
    from easyeda_powertoys.assembly import Part
    from easyeda_powertoys.delivery import variant_review

    def part(ref, fit, code=""):
        return Part(ref, {}, code, fit, True, True, None, {})

    parts = [
        part("C1", "dnp"),
        part("H1", "manual"),
        part("J1", "manual"),
        part("D1", "smt", "C123"),
    ]
    films = {
        "assembly": {
            "mechanical": ["H1"],
            "dnp": ["C1"],
            "bom": [{"Designator": "D1,J1", "Supplier Part": ""}],
        },
        "layers": {
            "top": {
                "stencil": {
                    "targets": {
                        "J1.1": {"windows": [3]},
                        "D1.2": {"windows": [1]},
                        "C1.1": {"windows": [0]},
                    }
                }
            },
            "bottom": {"stencil": None},
        },
    }
    initial = deepcopy(films)
    view = variant_review(films, parts)
    assert view["groups"] == {
        "mechanical": ["H1"],
        "dnp": ["C1"],
        "manual": ["J1"],
        "smt": ["D1"],
    }
    assert view["non_smt_paste"] == [
        {"side": "top", "target": "C1.1", "fit": "dnp", "windows": [0]},
        {"side": "top", "target": "J1.1", "fit": "manual", "windows": [3]},
    ]
    assert view["missing_both"] == ["J1"]
    assert view["supplier_differences"] == [{"ref": "D1", "lcsc": "C123", "native": ""}]
    assert films == initial
    with pytest.raises(ValueError):
        variant_review(films, parts[:-1])
    with pytest.raises(ValueError):
        variant_review(films, [part("C1", "smt"), *parts[1:]])
    films["assembly"]["bom"][0]["Supplier Part"] = "C666"
    with pytest.raises(ValueError):
        variant_review(films, parts)


def test_variant_inspection_option(tmp_path):
    from easyeda_powertoys.inspection import inspect_design, parse

    assert (
        parse(["x", "y", "z", "--variant", "factory.json"]).variant.name
        == "factory.json"
    )
    r = inspect_design(
        tmp_path / "p",
        tmp_path / "check",
        tmp_path / "films",
        variant=tmp_path / "factory.json",
    )
    assert r["missing"] == ["project"] and r["approval"] is None


def test_design_limits_have_cli_and_api_parity(tmp_path):
    import pytest
    from easyeda_powertoys.inspection import inspect_design, parse

    options = {
        "maximum_acute": 0,
        "maximum_pad_notches": 1,
        "minimum_courtyard_mm": 0.15,
        "courtyard_layer": 76,
        "minimum_rail_mm2": [("V", 2, 4.0)],
    }
    args = parse(
        [
            "p",
            "c",
            "f",
            "--maximum-acute",
            "0",
            "--maximum-pad-notches",
            "1",
            "--minimum-courtyard-mm",
            ".15",
            "--courtyard-layer",
            "76",
            "--minimum-rail-mm2",
            "V",
            "2",
            "4",
        ]
    )
    report = inspect_design(tmp_path / "absent", "c", "f", **options)
    assert all(
        report["requests"][k] == getattr(args, k) == v for k, v in options.items()
    )
    assert report["approval"] is None
    for limits in [
        {"maximum_acute": True},
        {"maximum_acute": -1},
        {"maximum_pad_notches": True},
        {"maximum_pad_notches": -1},
        {"maximum_pair_mm": 4.0},
        {"minimum_courtyard_mm": 0.1},
        {"courtyard_layer": 0, "minimum_courtyard_mm": 0.1},
        {"minimum_rail_mm2": [("A", 1, 1), ("A", 1, 2)]},
        {"minimum_rail_mm2": [("B", 1, float("inf"))]},
        {"minimum_rail_mm2": [("A", 0, 1)]},
        {"minimum_rail_mm2": [("A", 1, 0)]},
    ]:
        with pytest.raises(ValueError):
            inspect_design(tmp_path / "absent", "c", "f", **limits)
    with pytest.raises(SystemExit) as error:
        parse(["p", "c", "f", "--minimum-rail-mm2", "N", "1", "nan"])
    assert error.value.code == 2


def test_installed_inspection_recipe():
    from pathlib import Path

    source = Path(__file__).parents[1] / "examples/pcb_inspection.py"
    run = subprocess.run(
        [sys.executable, "-IB", str(source)], capture_output=True, text=True, check=True
    )
    report = json.loads(run.stdout)
    assert len(report["gap"]) == 1 and abs(report["gap"][0]["actual"] - 0.05) < 1e-8
    assert report["bypass"][0]["first"][0]["length_mm"] == 3
    (notch,) = report["pad_notches"]["preview"]
    assert abs(notch["angle"] - 45) < 1e-8
    assert report["pad_notches"]["exposed"] == []


def test_non_strict_review_separates_missing_and_failed_receipt_copper(monkeypatch):
    from easyeda_powertoys import inspection

    monkeypatch.setattr(
        inspection, "compare_connections", lambda r: {"differences": []}
    )
    proof = {
        "sha256": "test",
        "summary": {
            "status": "warnings",
            "pcb_drc": 0,
            "geometry": {
                "shorts": [],
                "isolated_fills": [],
                "open_ends": [],
                "disconnected": {},
                "inside_drill": ["buried"],
            },
        },
        "report": {
            "pcb": "P",
            "sheets": {},
            "drc": {
                "state": "passed",
                "failedItems": 0,
                "totalCount": 0,
                "violations": [],
                "groups": [{"count": 0}],
            },
        },
    }
    result = {"missing": [], "failed": [], "warnings": []}
    inspection.inspect_native(result, proof)
    assert result["failed"] == ["native.copper.inside_drill"]
    assert result["missing"] == ["native.copper.point_contacts"]
    assert result["warnings"] == ["native.status"]
