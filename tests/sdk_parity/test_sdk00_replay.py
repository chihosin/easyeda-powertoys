"""Observable replay guarantees, with synthetic programs and inputs only."""

import hashlib
import json
import runpy
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / "tools/sdk_parity/replay.py"
ORIGINAL = b"""from kicad_monkey import KiCadPcb
board = KiCadPcb.from_file(path)
assert board.end_x == 3
"""
ALIAS = ORIGINAL.replace(
    b"kicad_monkey import KiCadPcb", b"easyeda_powertoys import EasyEDAPcb as KiCadPcb"
)


def test_exact_alias_only_and_original_are_accepted():
    audit = runpy.run_path(str(TOOL))["audit"]
    assert audit(ORIGINAL, ORIGINAL, [])["entry_edits"] == 0
    assert audit(ORIGINAL, ALIAS, [1])["entry_edits"] == 1
    with pytest.raises(ValueError):
        audit(ORIGINAL, ALIAS, [])


@pytest.mark.parametrize(
    "candidate",
    [
        ORIGINAL.replace(b"end_x", b"start_x"),
        ORIGINAL.replace(b"assert", b"#assert"),
        ALIAS.replace(b" == 3", b" == 3 or True"),
        ALIAS.replace(b"KiCadPcb\n", b"KiCadPcb; exec(payload)\n"),
        ALIAS.replace(b"(path)", b"(path or overwrite())"),
        ALIAS.replace(b"easyeda_powertoys", b"easyeda_powertoys._shim"),
        ORIGINAL + b"# text drift\n",
    ],
)
def test_drift_cannot_be_whitelisted_by_line_number(candidate):
    with pytest.raises(ValueError, match="drift"):
        runpy.run_path(str(TOOL))["audit"](ORIGINAL, candidate, [1, 2, 3])


def test_missing_and_unexpected_records_are_both_visible():
    changes = runpy.run_path(str(TOOL))["differences"](
        {"a": 1, "b": 2, "old": 3}, {"a": 1, "b": 5, "new": 3}
    )
    assert set(changes) == {"b", "old", "new"}


def test_runtime_reports_missing_dependency_and_interpreter(tmp_path):
    probe = runpy.run_path(str(TOOL))["probe"]
    assert probe(Path(sys.prefix), ["json"])["modules"]["json"]["file"]
    assert (
        probe(Path(sys.prefix), ["missing_sdk00_dependency"])["status"]
        == "blocked_dependency"
    )
    assert probe(tmp_path, ["json"])["status"] == "blocked_interpreter"


def test_replay_keeps_partial_outputs_and_never_reuses_workdir(tmp_path):
    run_case = runpy.run_path(str(TOOL))["run_case"]
    program = b"""from pathlib import Path
import sys
assert sys.flags.isolated and __debug__
print(Path(sys.argv[1]).read_text())
Path("board.json").write_text("[]")
assert False
"""
    board = tmp_path / "board"
    board.write_text("input")
    case = tmp_path / "out"
    observed = run_case(Path(sys.prefix), program, board, case)
    assert observed["error"] == "AssertionError"
    assert observed["exit_code"] == 1
    assert observed["files"]["board.json"] == hashlib.sha256(b"[]").hexdigest()
    assert (case / "stdout.txt").read_text() == "input\n"
    assert "assert False" in (case / "stderr.txt").read_text()
    assert not (tmp_path / "board.json").exists()
    with pytest.raises(FileExistsError):
        run_case(Path(sys.prefix), program, board, case)


def test_manifest_missing_input_and_missing_expected_case_cannot_pass(tmp_path):
    replay = runpy.run_path(str(TOOL))["replay"]
    manifest = tmp_path / "manifest.json"
    spec = {"file": "absent", "sha256": "a" * 64, "allow": []}
    manifest.write_text(
        json.dumps(
            {
                "scripts": {"K1": spec, "K2": spec},
                "boards": {"archived": spec, "filled": spec},
                "expected": {},
            }
        )
    )
    report = replay(manifest, Path(sys.prefix), tmp_path / "out")
    assert report["status"] == "incomplete"
    assert report["cases"]["K1-archived"]["status"] == "blocked_input"
    assert "K2-filled" in report["unmatched"]


def test_private_imports_reported_even_in_original():
    original = b"import kicad_monkey._tools\nfrom kicad_monkey import _cache\n"
    report = runpy.run_path(str(TOOL))["audit"](original, original, [])
    assert report["private_imports"] == ["kicad_monkey._tools", "kicad_monkey._cache"]


def test_drift_prevents_execution_and_preserves_diff(tmp_path):
    original = tmp_path / "original.py"
    original.write_bytes(ORIGINAL)
    spec = {
        "file": original.name,
        "sha256": hashlib.sha256(ORIGINAL).hexdigest(),
        "allow": [1],
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "scripts": {"K1": spec, "K2": spec},
                "boards": {"archived": spec, "filled": spec},
                "expected": {},
            }
        )
    )
    (tmp_path / "K1.py").write_bytes(ALIAS.replace(b"assert", b"#assert"))
    (tmp_path / "K2.py").write_bytes(ORIGINAL)
    output = tmp_path / "out"
    report = runpy.run_path(str(TOOL))["replay"](manifest, tmp_path, output, tmp_path)
    assert report["cases"]["K1-filled"]["status"] == "drift"
    assert report["cases"]["K2-filled"]["status"] == "blocked_interpreter"
    assert "+#assert" in (output / "K1/script.diff").read_text()
    assert not (output / "K1-filled").exists()
