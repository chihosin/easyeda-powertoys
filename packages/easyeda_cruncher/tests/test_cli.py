import json
import os
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest
from easyeda_powertoys import Project


def run(exe, *args, status=0):
    result = subprocess.run(
        [exe, *args],
        check=False,
        capture_output=True,
        env={**os.environ, "PATH": ""},
        timeout=15,
    )
    assert result.returncode == status, result
    if status == 2:
        assert not result.stdout and b"usage:" in result.stderr
    else:
        assert not result.stderr
    return result.stdout


def test_installed_versions_and_help(command):
    info = json.loads(run(command, "--build-info"))
    for dist in ("easyeda-cruncher", "easyeda-powertoys"):
        assert info[dist] == metadata.version(dist)
    assert "EPRJ3" in info["native-index"]
    assert "gerbonara" in info["optional"]
    report = run(command, "version")
    assert report == run(command, "--version") == run(command.with_name("ecr"), "-V")
    assert (
        report.splitlines()[0]
        == b"easyeda-cruncher " + info["easyeda-cruncher"].encode()
    )
    assert b"native-index" in run(command, "-h")
    for name in ("version", "native-index", "session-check"):
        assert name.encode() in run(command, name, "--help")
    for args in ([], ["native-index"], ["version", "--oops"], ["session-check"]):
        run(command, *args, status=2)


def test_index_and_conflicts(command, manifest, tmp_path):
    index = ["native-index", "--path", manifest]
    project = Project.read(manifest)
    assert json.loads(run(command, *index)) == project.summary()
    assert json.loads(run(command, *index, "--board", "board"))["selected"] == "board"
    output = tmp_path / "output"
    output.mkdir()
    path = output / "report.json"
    for flag in ("--board", "--net"):
        error = run(command, *index, flag, "absent", "--out", path, status=1)
        assert json.loads(error)["error"]["code"] == "INVALID_PROJECT"
        assert not list(output.iterdir())
    saved = run(command, *index, "--net", "n", "--out", path)
    assert json.loads(saved) == project.board().pcb.connections("n")
    assert path.read_bytes() == saved
    error = run(command, *index, "--out", path, status=1)
    assert json.loads(error)["error"]["code"] == "FILESYSTEM_ERROR"
    assert list(output.iterdir()) == [path] and path.read_bytes() == saved
    assert run(command, *index, "--net", "n", "--out", output / "retry") == saved
    error = run(command, "native-index", "--path", tmp_path / "absent", status=1)
    assert json.loads(error)["error"]["code"] == "FILESYSTEM_ERROR"
    assert Project.read(manifest).digest == project.digest


def test_reject_link_and_project_output(command, manifest, tmp_path):
    directory_link = tmp_path / "alias"
    directory_link.symlink_to(manifest.parent, target_is_directory=True)
    dangling = tmp_path / "dangling"
    dangling.symlink_to(manifest.parent / "new.json")
    for out in (directory_link / "new", manifest.parent / "new", dangling):
        error = run(command, "native-index", "--path", manifest, "--out", out, status=1)
        assert json.loads(error)["error"]["code"] == "FILESYSTEM_ERROR"
        assert not out.exists()
    assert dangling.is_symlink()


def test_interrupted_publication(manifest, tmp_path, monkeypatch):
    from easyeda_cruncher.output import publish

    def competitor(stage, dest):
        Path(dest).write_bytes(b"winner")
        raise FileExistsError()

    monkeypatch.setattr(os, "link", competitor)
    output = tmp_path / "out"
    output.mkdir()
    path = output / "result"
    with pytest.raises(FileExistsError):
        publish(path, b"loser", manifest.parent)
    assert list(output.iterdir()) == [path] and path.read_bytes() == b"winner"


def test_no_offline_process_or_client_import(manifest):
    code = """
import runpy, sys
def audit(event, args):
    if event in {'subprocess.Popen', 'os.system', 'os.posix_spawn', 'os.exec', 'os.fork'}:
        raise AssertionError((event, args))
sys.addaudithook(audit)
try:
    runpy.run_module("easyeda_cruncher", run_name="__main__")
finally:
    assert not {'easyeda_powertoys.client', 'easyeda_powertoys._desktop',
                'easyeda_powertoys.routing'} & sys.modules.keys()
"""
    for args in (["version"], ["native-index", "--path", manifest, "--net", "n"]):
        assert run(sys.executable, "-IB", "-c", code, *args)


def test_shared_install_contract(command, manifest):
    import easyeda_powertoys as sdk
    from easyeda_powertoys.native_cli import native_display, native_index

    assert sdk.__version__ == metadata.version("easyeda-powertoys")
    p = Project.read(manifest)
    expected = native_display(p, digest=p.digest, net="n", expected="on")
    assert expected.updates()
    for cli in (command, command.with_name("easyeda-powertoys")):
        args = ("native-index", "--path", manifest)
        assert json.loads(run(cli, *args)) == native_index(p)
        assert json.loads(run(cli, *args, "--net", "n")) == native_index(p, net="n")
        preview = (
            "native-display",
            "--path",
            manifest,
            "--net",
            "n",
            "--expected",
            "on",
            "--digest",
        )
        assert json.loads(run(cli, *preview, p.digest)) == expected.preview()
        assert (
            json.loads(run(cli, *preview, "wrong", status=1))["error"]["code"]
            == "INVALID_PROJECT"
        )
        assert (
            json.loads(run(cli, *args, "--net", "absent", status=1))["error"]["code"]
            == "INVALID_PROJECT"
        )
    with pytest.raises(ValueError, match="on or off"):
        native_display(p, digest=p.digest, net="n", expected="invalid")
    assert p.digest == Project.read(manifest).digest
