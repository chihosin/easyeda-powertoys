import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest
from easyeda_powertoys import EasyEDAError, Project
from easyeda_powertoys.pcb import PCB


def test_four_commands_and_rejections(board, command):
    def run(name, *args, status=0):
        result = subprocess.run(
            [command, "pcb", name, "--path", board.manifest, *args],
            check=False,
            capture_output=True,
            env={**os.environ, "PATH": ""},
            timeout=10,
        )
        assert result.returncode == status, result
        if status == 2:
            assert b"usage:" in result.stderr
            return None
        assert not result.stderr
        return json.loads(result.stdout)

    assert run("inspect", "--refs", "r1") == PCB(board).inspect(refs=["R1"])
    assert run("rules", "--net", "n")["status"] == "unresolved"
    args = ["--refs", "R1", "--digest", board.digest]
    edit = run("place-silk", *args, "--offset-mm", "0,-0.254", "--dry-run")
    assert edit["actions"][0]["value"] == {"y": 10}
    assert run("props", *args, "--set", "Extra=abc")["actions"][0]["expected"] is None
    for kind, options in [
        ("inspect", ["--refs", "wrong"]),
        ("rules", ["--net", "missing"]),
        ("props", [*args, "--set", "Extra=X", "--set", "Extra=Y"]),
        ("props", [*args, "--delete", "Footprint"]),
        ("place-silk", [*args, "--angle", "nan"]),
        ("place-silk", ["--refs", "R1", "--digest", "stale"]),
    ]:
        assert run(kind, *options, status=1)["error"]["code"] == "INVALID_PROJECT"
    run("props", *args, "--delete", "x", "--apply", "copy", status=2)
    assert Project.read(board.manifest).digest == board.digest


def test_offline_does_not_launch_pro(board):
    code = """
import sys
def audit(event, args):
    if event in {"subprocess.Popen","os.system","os.posix_spawn","os.exec","os.fork"}:
        raise AssertionError(event)
sys.addaudithook(audit)
from easyeda_cruncher._cli import main
for command in (["inspect"],["rules"],["props","--set","Notes=copy"],["place-silk","--angle","30"]):
    if len(command)>1:
        command += ["--refs","R1","--digest",sys.argv[2]]
    assert main(["pcb", *command, "--path",sys.argv[1]])==0
assert not {"easyeda_powertoys.client","easyeda_powertoys.routing"} & sys.modules.keys()
"""
    result = subprocess.run(
        [sys.executable, "-IB", "-c", code, board.manifest, board.digest],
        check=False,
        capture_output=True,
        env={**os.environ, "PATH": ""},
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert len(result.stdout.splitlines()) == 4


@pytest.mark.parametrize("failure", ["count", "same_count", "rule", "mirror"])
def test_no_publication_for_unsafe_copy(board, monkeypatch, failure, tmp_path):
    from easyeda_cruncher import display

    opened = []
    destination = tmp_path / "out"
    health = {
        "mode": "HALF_OFFLINE",
        "bridge": {"connected": True, "versionMatch": True},
    }
    client = SimpleNamespace(doctor=lambda **kw: health)

    def read(client, manifest):
        opened.append(manifest)
        assert manifest != board.manifest
        changed = len(opened) == 2
        drc = {
            "totalCount": 1,
            "violations": ["first"],
            "state": "failed",
            "failedItems": 1,
        }
        source = (manifest.parent / "a.epcb2").read_text()
        if changed and failure == "count":
            drc["totalCount"] = 2
        if changed and failure == "same_count":
            drc["violations"] = ["different"]
        if changed and failure == "mirror":
            source = source.replace('"mirror":true', '"mirror":false')
        return {
            "pcb": "pcb",
            "board": "board",
            "session": str(len(opened)),
            "version": "4",
            "drc": drc,
            "ruleSet": {"new": changed and failure == "rule"},
            "source": source,
        }

    monkeypatch.setattr(display, "Client", lambda *_: client)
    monkeypatch.setattr(display, "examine", read)
    monkeypatch.setattr("easyeda_powertoys.native.validate_source", lambda *_: None)
    edit = PCB(board).place_silk(["R1"], expected_digest=board.digest, angle=30)
    with pytest.raises(EasyEDAError, match="DRC|rule change|mirror"):
        display.apply_display(board, edit, destination, tmp_path / "stub")
    assert len(set(opened)) == 2 and not destination.exists()
    assert Project.read(board.manifest).digest == board.digest


def test_rules_copy_rejects_stale_and_unauthorized_checks(board, command, tmp_path):
    out = tmp_path / "published"
    for options in (
        ["--run-drc"],
        ["--run-drc", "--digest", "stale", "--apply", out, "--client", "missing"],
        [
            "--refill-zones",
            "--digest",
            board.digest,
            "--apply",
            out,
            "--client",
            "missing",
        ],
    ):
        result = subprocess.run(
            [command, "pcb", "rules", board.manifest, *options],
            capture_output=True,
            check=False,
            env={**os.environ, "PATH": ""},
            timeout=10,
        )
        assert (
            result.returncode == 1
            and json.loads(result.stdout)["error"]["code"] == "INVALID_PROJECT"
        )
        assert not out.exists()


def test_refill_rejects_invalid_draft_before_open(manifest, monkeypatch, tmp_path):
    from easyeda_cruncher import pcb_check

    with (manifest.parent / "a.epcb2").open("a") as stream:
        stream.write('\n{"type":"POUR","id":"zone"}||{"layerId":1}|\n')
    (manifest.parent / "side.ecfg").write_text('{"type":"DOCHEAD"}||{"uuid":"u"}|')
    project = Project.read(manifest)
    calls = []

    def validate(*args):
        assert args[:2] == ("format", "validate")
        calls.append(args[3])
        valid = args[3].endswith("a.epcb2")
        return {"ok": valid, "summary": {"error": int(not valid)}}

    client = SimpleNamespace(
        doctor=lambda **kw: {
            "mode": "HALF_OFFLINE",
            "bridge": {"connected": True, "versionMatch": True},
        },
        _desktop=SimpleNamespace(call=validate),
        open_project=lambda *_: pytest.fail("opened an invalid draft"),
    )
    monkeypatch.setattr(pcb_check, "Client", lambda _: client)
    out = tmp_path / "new"
    with pytest.raises(EasyEDAError, match="Workspace retained") as failure:
        pcb_check.check_copy(project, out, tmp_path / "stub", refill=True)
    assert failure.value.code == "INVALID_SOURCE"
    assert failure.value.diagnostics["path"] == calls[-1]
    assert len(calls) == 2 and calls[-1].endswith("side.ecfg")
    assert not out.exists() and Project.read(manifest).files == project.files


def test_native_check_refuses_disk_change(board, monkeypatch, tmp_path):
    from easyeda_cruncher import pcb_check

    out = tmp_path / "new"

    def read(client, manifest, *, repour):
        assert not repour and manifest != board.manifest
        (manifest.parent / "unexpected").write_bytes(b"changed")
        return {}

    monkeypatch.setattr(pcb_check, "Client", lambda _: object())
    monkeypatch.setattr(pcb_check, "require_local", lambda *_: None)
    monkeypatch.setattr(pcb_check, "examine", read)
    with pytest.raises(EasyEDAError, match="read-only"):
        pcb_check.check_copy(board, out, tmp_path / "stub", refill=False)
    assert not out.exists() and Project.read(board.manifest).files == board.files
