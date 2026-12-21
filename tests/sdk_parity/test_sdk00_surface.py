"""Behavioral fixtures for the offline contract tools, independent of either SDK."""

import json
import runpy
import subprocess
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[2] / "tools" / "sdk_parity"


def inspect_sample(tmp_path, monkeypatch, source):
    path = tmp_path / "sample.py"
    path.write_text(source)
    spec = spec_from_file_location("sample", path)
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    spec.loader.exec_module(module)
    return runpy.run_path(str(TOOLS / "surface.py"))["snapshot"](module)


SOURCE = """
from dataclasses import dataclass, field
from enum import Enum

__all__ = ["Board", "Mode", "Settings", "reset"]

class Mode(Enum):
    A = 'a'
    ALSO_A = 'a'

class Base:
    @property
    def objects(self):
        return []

class Board(Base):
    def __init__(self):
        self.layers: list[str] = []

    def set_value(self, *, create=False):
        if not create:
            raise KeyError()

@dataclass(frozen=True)
class Settings:
    tags: list = field(default_factory=list)

def reset():
    pass
"""


def test_snapshot_records_inherited_properties_fields_and_aliases(
    tmp_path, monkeypatch
):
    rows = inspect_sample(tmp_path, monkeypatch, SOURCE)["rows"]
    assert rows["Board.objects"]["kind"] == "property"
    assert rows["Board.objects"]["qualname"] == "Base.objects"
    assert rows["Board.objects"]["write"] is False
    assert rows["Board.layers"]["write"] is True
    assert rows["Board.layers"]["annotation"] == "list[str]"
    assert rows["Board.set_value"]["error"] == ["KeyError"]
    assert rows["Board.set_value"]["default"] == {"create": "False"}
    assert rows["Settings.tags"]["write"] is False
    assert "list" in rows["Settings.tags"]["default"]
    assert rows["Mode"]["enum"] == [["A", "'a'"], ["ALSO_A", "'a'"]]
    assert rows["reset"]["signature"] == "()"


def test_cli_drift_and_recovery(tmp_path, monkeypatch):
    original = tmp_path / "original.json"
    candidate = tmp_path / "candidate.json"
    frozen = json.dumps(inspect_sample(tmp_path, monkeypatch, SOURCE))
    original.write_text(frozen)
    changed = SOURCE.replace("@property", "").replace("*, create", "create")
    changed = changed.replace("reset", "restart").replace("restart()", "restart(force)")
    candidate.write_text(json.dumps(inspect_sample(tmp_path, monkeypatch, changed)))

    def compare():
        return subprocess.run(
            [sys.executable, "-IB", TOOLS / "surface.py", "diff", original, candidate],
            check=False,
            capture_output=True,
            text=True,
        )

    drift = compare()
    assert drift.returncode == 1, drift.stderr
    result = json.loads(drift.stdout)
    assert result["removed"] == ["reset"]
    assert result["added"] == ["restart"]
    assert "kind" in result["changed"]["Board.objects"]
    assert "signature" in result["changed"]["Board.set_value"]
    candidate.write_text(frozen)
    assert compare().returncode == 0
    assert original.read_text() == frozen


def test_missing_export_is_blocked(tmp_path, monkeypatch):
    result = inspect_sample(
        tmp_path,
        monkeypatch,
        SOURCE
        + """
__all__.append("extra")
def __getattr__(name):
    raise ModuleNotFoundError("optional_dependency")
""",
    )
    assert "optional_dependency" in result["blocked"]["extra"]


def test_unreviewed_script_fails_closed(tmp_path):
    review = runpy.run_path(str(TOOLS / "surface_matrix.py"))
    path = tmp_path / "query.py"
    path.write_text("pcb.objects()")
    with pytest.raises(ValueError, match="K0"):
        review["script_uses"]("K0", path)


def test_mapping_keeps_unmatched_entries_and_detects_signature_change(
    tmp_path, monkeypatch
):
    before = inspect_sample(tmp_path, monkeypatch, SOURCE)
    candidate = SOURCE.replace("Board", "NewBoard").replace("reset()", "reset(force)")
    after = inspect_sample(tmp_path, monkeypatch, candidate)
    compare = runpy.run_path(str(TOOLS / "surface.py"))["compare"]
    result = compare(
        before,
        after,
        {
            "Board": {"class": "B", "target": "NewBoard"},
            "Board.objects": {"class": "A", "target": "NewBoard.objects"},
            "reset": {"class": "A", "target": "reset"},
            "Mode": {"class": "D", "target": None},
        },
    )
    assert result["removed"] == []
    assert "Mode" in result["added"]
    assert result["changed"] == {"reset": {"signature": ["()", "(force)"]}}


def test_absent_dependency_does_not_pass_as_empty_surface():
    command = [sys.executable, "-IB", TOOLS / "surface.py", "snapshot", "absent_sdk00"]
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    assert result.returncode == 2
    blocked = json.loads(result.stdout)
    compare = runpy.run_path(str(TOOLS / "surface.py"))["compare"]
    assert (
        "ModuleNotFoundError" in compare(blocked, blocked)["blocked"][0]["absent_sdk00"]
    )


def test_classification_preserves_native_differences_and_independent_members():
    review = runpy.run_path(str(TOOLS / "surface_matrix.py"))
    row = {"kind": "field", "module": "kicad_monkey.pcb"}
    decide = review["decide"]
    assert decide("KiCadPcb.footprints", row, "B", "SDK03", "")[0] == "A"
    assert decide("KiCadPcb.to_sexp", row, "B", "SDK03", "")[0] == "D"
    assert decide("Footprint.path", row, "A", "SDK05", "")[0] == "C"
    assert decide("GrRect.start_x", row, "C", "SDK03", "")[0] == "A"
    assert decide("Barcode.locked", row, "D", "SDK03", "")[0] == "C"
