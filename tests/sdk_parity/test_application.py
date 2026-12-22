"""Exercise the portable command against public geometry and on-disk evidence."""

import json
from pathlib import Path
from runpy import run_path

import pytest
from shapely import box

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools/sdk_parity/application.py"
board = run_path(str(Path(__file__).parent / "metrics/test_sdk11_metrics.py"))["board"]


@pytest.fixture
def app():
    return run_path(str(TOOL))


def test_missing_bundle_has_no_decision(app, tmp_path, capsys):
    args = [str(tmp_path / name) for name in ("absent.eprj3", "check.json", "films")]
    assert app["main"](args) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "incomplete" and result["missing"]
    assert not result["failed"] and "copper" not in result


def test_invalid_receipt_is_not_missing(app, tmp_path, capsys):
    from easyeda_powertoys import EasyEDAPcb

    files = EasyEDAPcb.new().project.write_project(tmp_path / "draft")
    check = tmp_path / "tampered.json"
    check.write_text('{"schema":"native-check/2","sha256":"wrong"}')
    assert app["main"]([str(files.project_file), str(check), str(tmp_path)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["failed"] and "copper" not in result


def test_pair_and_return_decisions_are_separate(board, app):
    board.zones.extend([("G", 15, box(-1, -1, 4, 2)), ("G", 15, box(6, -1, 12, 2))])
    board.pour_ids = ("left", "right")
    args = app["parse"](
        [
            "a",
            "b",
            "c",
            "--pair",
            "A.1",
            "B.1",
            "X.1",
            "Y.1",
            "--tolerance-mm",
            "0.5",
            "--signal",
            "P",
            "--reference-net",
            "G",
            "--reference-layer",
            "1:15",
        ]
    )
    report = app["measure"](board, args)
    assert report["pair"]["skew"] == 1
    assert "pair.skew" in report["failed"]
    assert report["reference"]["P"][1]["missing_length"] == pytest.approx(2)
    assert "reference.P.1" in report["failed"]
    assert report["copper"]["minimum"]["mm"] > 0
    json.dumps(report, default=app["encode"], allow_nan=False)
    board.traces.pop()
    report = app["measure"](board, args)
    assert report["pair"]["matched"] is None
    assert "pair.skew" in report["missing"] and "pair.skew" not in report["failed"]


def test_explicit_threshold_and_reference_layer_required(app):
    for flags in (
        ["--pair", "A.1", "B.1", "X.1", "Y.1"],
        ["--signal", "P", "--reference-net", "G"],
        ["--minimum-gap-mm", "nan"],
    ):
        with pytest.raises(SystemExit):
            app["parse"](["a", "b", "c", *flags])


def test_malformed_check_still_returns_failed_json(app, tmp_path, capsys):
    from easyeda_powertoys import EasyEDAPcb

    files = EasyEDAPcb.new().project.write_project(tmp_path / "draft")
    check = tmp_path / "bad.json"
    check.write_text("[]")
    assert app["main"]([str(files.project_file), str(check), str(tmp_path)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["failed"] == ["native"]
    assert "native" in result["diagnostics"] and result["approval"] is None


def test_missing_reference_assignment_does_not_erase_minimum(board, app):
    args = app["parse"](
        [
            "a",
            "b",
            "c",
            "--minimum-gap-mm",
            "0.55",
            "--signal",
            "P",
            "--reference-net",
            "G",
            "--reference-layer",
            "2:1",
        ]
    )
    report = app["measure"](board, args)
    assert "reference.P" in report["missing"] and "reference.P" in report["diagnostics"]
    assert report["copper"]["minimum"]["mm"] == pytest.approx(0.4)
    assert "copper.minimum" in report["failed"]
