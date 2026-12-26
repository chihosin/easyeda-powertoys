"""Offline contracts for the optional Skill, with no Node or client dependency."""

import json
import subprocess
from types import SimpleNamespace

import pytest
from easyeda_cruncher import official
from easyeda_cruncher._cli import parser
from easyeda_cruncher.official_reports import discrepancies, summarize


def test_drc_requires_complete_consistent_evidence():
    report = {
        "mode": "routed",
        "skipped": [],
        "errors": 1,
        "warnings": 0,
        "score": 88,
        "counts": {"pads": 2, "tracks": 0, "vias": 0, "pours": 0},
        "findings": [{"code": "D004", "level": "error", "net": "LINK", "msg": "open"}],
    }
    assert summarize("drc", report, 1, 1)["disconnected"] == ["LINK"]
    for bad in (
        {"skipped": ["D004"]},
        {"truncated": True},
        {"findings": []},
        {"score": True},
        {"mode": "placed-only"},
    ):
        with pytest.raises(ValueError):
            summarize("drc", report | bad, 1, 1)
    with pytest.raises(ValueError, match="Exit"):
        summarize("drc", report, 0, 1)
    records = {"drc": {"disconnected": []}, "validate": {"errors": 0}}
    conflicts = discrepancies(
        records, {"status": "MISSING_COPPER"}, {"status": "invalid"}
    )
    assert {row["check"] for row in conflicts} == {"D004", "validate"}


def test_padcheck_cannot_pass_after_ignoring_mapped_pads():
    report = {
        "counts": {"pads": 0, "holes": 0, "vias": 0, "components": 2, "bodies": 0},
        "errors": [],
        "warnings": [],
        "summary": {},
        "warningSummary": {},
    }
    with pytest.raises(ValueError, match="0 pads inspected for 8 saved"):
        summarize("padcheck", report, 0, 2, pad_mappings=8)


def test_capture_large_failure_and_incomplete_output(tmp_path, monkeypatch):
    payload = json.dumps({"errors": ["x" * 70000], "warnings": []}).encode()

    def execute(argv, *, stdout, stderr, timeout, **kwargs):
        assert timeout == 5
        stderr.write(b"detail")
        if not data:
            raise subprocess.TimeoutExpired(argv, timeout)
        stdout.write(data)
        return subprocess.CompletedProcess(argv, 1)

    monkeypatch.setattr(subprocess, "run", execute)
    for index, data in enumerate((payload, payload[:-1], b"")):
        out = tmp_path / str(index)
        out.mkdir()
        result = official._run(
            ["node"],
            tmp_path,
            out,
            SimpleNamespace(timeout=5),
            None,
            tmp_path,
            "validate",
            1,
        )
        assert (out / "validate.json").read_bytes() == data
        assert (out / "validate.stderr").read_bytes() == b"detail"
        assert result["exit_code"] == (1 if data else None)
        if index:
            assert result["incomplete"] and "errors" not in result
        else:
            assert result["errors"] == 1


def test_design_contract_and_explicit_rules():
    rules = {"clearance": 9, "trackWidth": 8, "edgeClearance": 12}
    layout = {"place": {"R1": [10, 20, 0]}}
    spec = {
        "board": {"width": 200, "height": 200},
        "parts": [{"id": "R1"}],
        "pcb": layout,
        "sch": layout,
    }

    def design(**fields):
        return official._design(json.dumps(spec | fields).encode(), rules)

    assert json.loads(design())["pcb"]["rules"] == rules
    for change in (
        {"units": "mm"},
        {"board": {"layers": 4}},
        {"parts": [{"ic": "U1"}]},
        {"parts": [{"side": "bottom"}]},
        {"pcb": layout | {"rules": {"clearance": 10}}},
    ):
        with pytest.raises(ValueError):
            design(**change)


def test_diagnose_rejects_project_output_and_modified_runtime(
    manifest, tmp_path, monkeypatch
):
    root = tmp_path / "skill"
    for name in ("scripts", "templates"):
        (root / name).mkdir(parents=True)
    (root / "package.json").write_bytes(b"{}")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a, 0, stdout=official.REVISION.encode()
        ),
    )

    def diagnose(out):
        args = parser().parse_args(
            [
                "official",
                "diagnose",
                "--path",
                str(manifest),
                "--skill-root",
                str(root),
                "--out",
                str(out),
                "--units",
                "mil",
                "--rules",
                "10",
                "8",
                "12",
            ]
        )
        official.dispatch(args)

    with pytest.raises(PermissionError):
        diagnose(manifest.parent / "unsafe")
    with pytest.raises(ValueError, match="pinned files"):
        diagnose(tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_diagnostic_copper_needs_every_key(monkeypatch):
    from types import SimpleNamespace

    from easyeda_cruncher import official
    from easyeda_powertoys.copper import CopperBoard

    audit = {
        "shorts": [],
        "open_ends": [],
        "disconnected": {},
        "isolated_fills": [],
        "inside_drill": [],
    }
    monkeypatch.setattr(
        CopperBoard, "from_project", lambda p: SimpleNamespace(audit=lambda: audit)
    )
    assert official._local(None)["status"] == "unverified"
    audit["point_contacts"] = []
    assert official._local(None)["status"] == "clear"
    audit["inside_drill"] = ["track"]
    assert official._local(None)["status"] == "findings"
