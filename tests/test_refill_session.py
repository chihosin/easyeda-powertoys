"""Failure injection only. Real editor receipts are exercised separately."""

import json
from types import SimpleNamespace

import pytest
from easyeda_powertoys import EasyEDADesign, Project, StaleDesignError, native
from easyeda_powertoys.eprj3 import inventory
from test_pcb import board


def test_no_write_on_stale_invalid_or_empty_request(tmp_path):
    d = EasyEDADesign.from_file(board(tmp_path / "source").manifest)
    out = tmp_path / "out"
    with pytest.raises(StaleDesignError):
        d.pcb.verify_copy(out, client=None, expected_digest="outdated")
    with pytest.raises(ValueError, match="repour"):
        d.pcb.verify_copy(out, client=None, expected_digest=d.version)
    assert not out.exists()


@pytest.mark.parametrize(
    "case", ["timeout", "mode", "bridge", "digest", "unsafe", "nested"]
)
def test_failure_artifacts_and_ownership(tmp_path, monkeypatch, case):
    p = board(tmp_path / "source")
    d = EasyEDADesign.from_file(p.manifest)
    d.pcb.authorize(nets=[], movable=["U1"])
    d.pcb.rotate("U1", 90)
    d.pcb._geometry.needs_repour = True
    original = inventory(p.manifest.parent)
    dest = tmp_path / "run"
    if case == "nested":
        dest = p.manifest.parent / "run"
    if case == "unsafe":
        dest.mkdir()
        (dest / "mine").write_text("kept")
    opened = []

    def refuse(*a, **kw):
        opened.append(a)
        raise AssertionError("unexpected native write")

    def checkpoint(*a, **kw):
        if case == "timeout":
            raise TimeoutError("test timeout")
        return {
            "mode": "ONLINE" if case == "mode" else "HALF_OFFLINE",
            "bridge": {"connected": True, "versionMatch": case != "bridge"},
        }

    client = SimpleNamespace(doctor=checkpoint, open_project=refuse)
    if case == "digest":
        monkeypatch.setattr(
            d,
            "save_copy",
            lambda *a, **kw: SimpleNamespace(path=p.manifest, digest="different"),
        )
    with pytest.raises((ValueError, TimeoutError, FileExistsError)):
        d.pcb.verify_copy(
            dest,
            client=client,
            expected_digest=d.version,
            movable=["U1"],
            allow_primitives=[("ATTR", "oDesignator")],
        )
    assert not opened and inventory(p.manifest.parent) == original
    if case == "unsafe":
        assert (dest / "mine").read_text() == "kept"
    elif case != "nested":
        assert not (dest / "receipt.json").exists()
        failure = json.loads((dest / "failure.json").read_text())
        assert failure["stage"] == "prepare" and failure["status"] == "failed"
        if case == "digest":
            assert "mismatch" in failure["error"]
    d.assert_current()


def test_refill_coverage_and_digest(tmp_path):
    p = board(tmp_path / "source")
    report = {
        "board": "A",
        "pcb": "P",
        "session": "s",
        "project": "q",
        "sheets": {},
        "rebuilt": {},
    }
    with pytest.raises(ValueError, match="page"):
        native.check_refill_identity(p, report)
    with pytest.raises(ValueError):
        native.verified(
            {"schema": "native-refill/1", "sha256": "wrong"}, "native-refill/1"
        )


def test_refill_requires_positive_counts_on_exact_pour_layers(tmp_path):
    from test_schematic import fixture, line

    manifest = fixture(tmp_path)
    pcb = tmp_path / "board.epcb2"
    rows = line("POUR", "top", layerId=1) + line("POUR", "bottom", layerId=2)
    pcb.write_text(pcb.read_text().replace("\n", "\n" + rows, 1))
    project = Project.read(manifest)
    saved = {
        "board": "board",
        "pcb": "pcb",
        "session": "s",
        "project": "q",
        "sheets": {"child": {}, "root": {}},
        "rebuilt": {"1": 1, "2": 2},
    }
    native.check_refill_identity(project, saved)
    for counts in ({"1": 1}, {"1": 1, "2": -1}, {"1": 1, "2": True}):
        with pytest.raises(ValueError, match="rebuilt"):
            native.check_refill_identity(project, dict(saved, rebuilt=counts))


def test_check_summary_json_boundary():
    original = {"geometry": {"minimum": (0.2, "J1.3", "t"), "points": [(1, 2)]}}
    restored = json.loads(json.dumps(original))
    assert native._summary_matches(original, restored)
    restored["geometry"]["points"][0][1] += 0.01
    assert not native._summary_matches(original, restored)


@pytest.mark.parametrize("case", ["incomplete", "failed", "stale", "extra", "changed"])
def test_bound_bundle_rejects_partial_or_changed_inputs(tmp_path, case):
    folder = tmp_path / "stage"
    folder.mkdir()
    if case == "failed":
        (folder / "failure.json").write_text("{}")
    kinds = ("preview", "preflight", "saved", "reopened", "delta")
    artifacts = {k + ".json": "0" * 64 for k in kinds}
    if case == "extra":
        artifacts["../bad"] = "0" * 64
    if case == "incomplete":
        artifacts.pop("saved.json")
    if case == "changed":
        (folder / "preview.json").write_text('{"changed":true}')
    receipt = native.seal(
        {
            "schema": "native-refill/1",
            "artifacts": artifacts,
            "baseline": "original",
            "status": "passed",
        }
    )
    (folder / "receipt.json").write_text(json.dumps(receipt))
    with pytest.raises(ValueError):
        native.verify_refill_bundle(
            folder, expected_digest="different" if case == "stale" else "original"
        )


@pytest.mark.parametrize("field", ["point_contacts", "inside_drill", "open_ends"])
def test_old_positive_cannot_override_current_copper(field, monkeypatch):
    from easyeda_powertoys.copper import CopperBoard

    project = SimpleNamespace(files={"pcb": "a"})
    clean = {
        "shorts": [],
        "disconnected": {},
        "open_ends": [],
        "isolated_fills": [],
        "point_contacts": [],
        "inside_drill": [],
    }
    proof = native.seal(
        {
            "schema": "native-check/2",
            "files": project.files,
            "summary": {"geometry": clean, "status": "warnings"},
        }
    )
    current = clean.copy()
    monkeypatch.setattr(
        CopperBoard,
        "from_project",
        lambda p, evidence: SimpleNamespace(audit=lambda: current),
    )
    native.require_copper(project, proof)
    current[field] = ["new failure"]
    with pytest.raises(ValueError, match="readback.*" + field):
        native.require_copper(project, proof)
    del clean[field]
    with pytest.raises(ValueError, match="receipt.*" + field):
        native.require_copper(project, proof)
