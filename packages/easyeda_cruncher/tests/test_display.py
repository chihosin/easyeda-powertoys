import json
import os
import subprocess

from easyeda_powertoys import Project


def test_preview_refuses_stale_source_and_existing_target(command, manifest, tmp_path):
    project = Project.read(manifest)

    def run(digest, expected, *args, status=0):
        result = subprocess.run(
            [command, "native-display", "--path", manifest, "--net", "n",
             "--digest", digest, "--expected", expected, *args],
            env={**os.environ, "PATH": ""}, check=False, capture_output=True, timeout=10,
        )
        assert result.returncode == status, result
        return json.loads(result.stdout)

    assert run(project.digest, "on") == {
        "baseline": project.digest,
        "actions": [dict(**project.board().pcb.net("n").location(),
                         field="retLine", expected=True, value=False)],
    }
    for digest, expected in [(project.digest, "off"), ("stale", "on")]:
        assert run(digest, expected, status=1)["error"]["code"] == "INVALID_PROJECT"
    dest = tmp_path / "old"
    dest.mkdir()
    sentinel = dest / "file"
    sentinel.write_text("existing")
    result = run(project.digest, "on", "--apply", dest, "--client", "unused", status=1)
    assert result["error"]["code"] == "FILESYSTEM_ERROR"
    assert sentinel.read_text() == "existing"
    assert Project.read(manifest).digest == project.digest


def test_failed_desktop_verification_does_not_publish(manifest, tmp_path, monkeypatch):
    import pytest
    from easyeda_cruncher import display
    from easyeda_powertoys import EasyEDAError

    project = Project.read(manifest)
    edit = project.edit(expected_digest=project.digest)
    edit.set(project.board().pcb.net("n"), "retLine", expected=True, value=False)
    output = tmp_path / "candidate"

    def interrupted(client, saved):
        assert saved.board().pcb.net("n").body["retLine"] is False
        assert not output.exists()
        raise InterruptedError("detached")

    monkeypatch.setattr(display, "Client", lambda _: object())
    monkeypatch.setattr(display, "require_local", lambda _: {})
    monkeypatch.setattr("easyeda_powertoys.native.validate_source", lambda *_: None)
    monkeypatch.setattr(display, "verify_display", interrupted)
    with pytest.raises(EasyEDAError, match="Workspace retained"):
        display.apply_display(project, edit, output, tmp_path / "unused")
    assert not output.exists()
    assert Project.read(manifest).files == project.files


def test_display_board_delta_requires_independent_raw_or_verified_readings(manifest):
    import pytest
    from easyeda_powertoys.copper import reopen_delta
    from easyeda_powertoys.design import Design
    from easyeda_powertoys.native import seal

    candidate = Project.read(manifest)
    pcb = candidate.board().pcb
    design = Design(candidate.streams[pcb.atoms[0].path].documents())
    raw = {"session": "first", "pcb": pcb.uuid}
    with pytest.raises(ValueError, match="Independent reopen"):
        reopen_delta(design, raw, raw.copy())
    wrapped = seal({"schema": "native-check/2", "report": raw.copy()})
    wrapped["report"]["session"] = "second"
    with pytest.raises(ValueError, match="native-check/2"):
        reopen_delta(design, raw, wrapped)
