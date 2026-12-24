"""Focused tests for the managed release channel and Skill ownership."""

import io
import json

from easyeda_powertoys import _manage
from easyeda_powertoys._cli import main


def test_public_release_selection(monkeypatch):
    releases = [
        {"tag_name": tag, "draft": draft, "prerelease": pre}
        for tag, draft, pre in [
            ("v1.0.0", True, False),
            ("v0.5.0rc10", False, True),
            ("v0.5.0rc9", False, True),
            ("v0.4.2", False, False),
            ("v0.4.2rc3", False, True),
        ]
    ]
    monkeypatch.setattr(
        _manage, "urlopen", lambda *a, **kw: io.BytesIO(json.dumps(releases).encode())
    )
    assert _manage._latest(False) == "0.4.2"
    assert _manage._latest(True) == "0.5.0rc10"


def test_skill_leaves_unrelated_links_untouched(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    target = tmp_path / ".agents/skills/easyeda-powertoys"
    assert main(["skill", "install"]) == 0
    assert (target / "SKILL.md").is_file()
    target.unlink()
    target.symlink_to(tmp_path / "other")
    assert main(["skill", "install"]) == 1
    assert main(["skill", "uninstall"]) == 1
    assert target.readlink() == tmp_path / "other"


def _managed(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = _manage._root()
    root.mkdir(parents=True)
    (root / ".powertoys-v1").touch()
    monkeypatch.setattr(_manage, "_active", lambda folder: folder == root)
    return root


def test_shared_skill_and_solver_lifecycle(tmp_path, monkeypatch):
    from easyeda_powertoys import _optional

    root = _managed(tmp_path, monkeypatch)
    (root / "current/skill").mkdir(parents=True)
    assert main(["skill", "install"]) == 0
    skill = tmp_path / ".agents/skills/easyeda-powertoys"
    assert skill.samefile(root / "current/skill")
    wrapper = tmp_path / "openems-python"
    wrapper.write_text("""#!/bin/sh
echo '{"openEMS":"0.37.0","CSXCAD":"0.7.0"}'
""")
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    for _ in range(2):
        assert main(["install", "openems"]) == 0
    assert json.loads((root / "openems/python.json").read_text()) == str(wrapper)
    assert main(["install", "openems", "--python", "/missing"]) == 1
    assert main(["uninstall", "openems"]) == 1
    assert main(["uninstall", "openems", "--yes"]) == 0
    assert wrapper.is_file() and skill.exists() and not (root / "openems").exists()

    def broken(root, folder, work):
        (folder / "partial").touch()
        raise ValueError("build failed")

    monkeypatch.setattr(_optional, "_build_solver", broken)
    assert main(["install", "openems", "--build"]) == 1
    assert not (root / "openems").exists()
    assert main(["install", "openems", "--python", "/missing"]) == 1
    assert not (root / "openems").exists()


def test_pro_download_verification_and_removal(tmp_path, monkeypatch):
    from easyeda_powertoys import _desktop, _optional

    root = _managed(tmp_path, monkeypatch)
    monkeypatch.setattr(_optional, "installed_clients", list)
    monkeypatch.setattr(_optional, "urlopen", lambda *a, **kw: io.BytesIO(b"corrupt"))
    monkeypatch.setattr(_optional.platform, "machine", lambda: "x86_64")
    assert main(["install", "easyeda"]) == 1
    assert not (root / "easyeda").exists()

    def fetch(folder, work, edition):
        assert edition == "mainland"
        exe = folder / "lceda-pro"
        exe.write_text("#!/bin/sh\necho 'JLCEDA Pro 4.1.128.test'\n")
        exe.chmod(0o755)
        return exe

    monkeypatch.setattr(_optional, "_fetch_client", fetch)
    assert main(["install", "easyeda", "--edition", "mainland"]) == 0
    client = root / "easyeda/lceda-pro"
    assert client.resolve() in _desktop.installed_clients()
    assert main(["--client", str(client), "install", "easyeda"]) == 0
    assert main(["uninstall", "easyeda", "--yes"]) == 0
    assert not client.exists()
    (root / "easyeda").symlink_to(tmp_path)
    assert main(["uninstall", "easyeda", "--yes"]) == 1
    assert (root / "easyeda").is_symlink()


def test_linux_arm_without_gmsh_wheel(tmp_path, monkeypatch):
    from argparse import Namespace

    names = [
        name.replace("-", "_") + "-0.5.0-py3-none-any.whl" for name in _manage.WHEELS
    ]
    (tmp_path / "SHA256SUMS").write_text(
        "".join("a" * 64 + "  " + n + "\n" for n in [*names, "constraints.txt"])
    )
    for arm, extra in [(True, ""), (False, "[solver]")]:
        monkeypatch.setattr(_manage, "_linux_arm", lambda arm=arm: arm)
        _, selected, _ = _manage._plan(Namespace(from_dir=tmp_path, version=None))
        assert selected["easyeda_kitherm-0.5.0-py3-none-any.whl"] == extra


def test_doctor_all_reports_both_failures(tmp_path, monkeypatch, capsys):
    from easyeda_powertoys import _desktop

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(_desktop, "installed_clients", list)
    assert main(["doctor", "--all"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert set(result["tools"]) == {"openems", "easyeda"}
    assert all(tool["status"] == "unavailable" for tool in result["tools"].values())
    assert not _manage._root().exists()


def test_local_feedback_has_no_project_or_account_data(tmp_path, monkeypatch, capsys):
    import socket
    import subprocess

    def forbidden(*args, **kwargs):
        raise AssertionError("Feedback must stay local")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setenv("GITHUB_TOKEN", "secret-value")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "customer.eprj3").write_text("confidential")
    for kind, form, heading in (
        ("missing", "feature_request", "Acceptance example"),
        ("usability", "usability", "Where it gets difficult"),
        ("bug", "bug_report", "Steps to reproduce"),
    ):
        assert main(["feedback", kind]) == 0
        raw = capsys.readouterr().out
        report = json.loads(raw)
        assert report["status"] == "local_draft"
        assert report["form"] == (
            f"https://github.com/chihosin/easyeda-powertoys/issues/new?template={form}.yml"
        )
        assert heading in report["body"] and "Python " in report["body"]
        for private in (
            str(tmp_path),
            "secret-value",
            "confidential",
            "customer.eprj3",
        ):
            assert private not in raw


def test_windows_layout_and_old_release_guard(tmp_path, monkeypatch):
    from argparse import Namespace

    import pytest

    monkeypatch.setattr(_manage, "WINDOWS", True)
    assert _manage._executable(tmp_path, "python") == tmp_path / "Scripts/python.exe"
    assert not list(_manage._commands(tmp_path))
    names = [p.replace("-", "_") + "-0.5.0-py3-none-any.whl" for p in _manage.WHEELS]
    manifest = tmp_path / "SHA256SUMS"
    manifest.write_text(
        "".join("a" * 64 + "  " + n + "\n" for n in [*names, "constraints.txt"])
    )
    args = Namespace(from_dir=tmp_path, version=None)
    with pytest.raises(ValueError, match="Windows"):
        _manage._plan(args)
    manifest.write_text(manifest.read_text() + "a" * 64 + "  install.ps1\n")
    assert _manage._plan(args)[0] == "0.5.0"


def test_windows_native_tools_require_existing_runtimes(tmp_path, monkeypatch):
    from easyeda_powertoys import _optional

    root = _managed(tmp_path, monkeypatch)
    monkeypatch.setattr(_optional, "WINDOWS", True)
    monkeypatch.setattr(_optional, "installed_clients", list)
    monkeypatch.setenv("PATH", "")
    assert main(["install", "easyeda"]) == 1
    assert main(["install", "openems", "--build"]) == 1
    assert not (root / "easyeda").exists()
    assert not (root / "openems").exists()
    interpreter = tmp_path / "solver tools/python.exe"
    monkeypatch.setattr(
        _optional, "_probe_solver", lambda python: {"python": str(python)}
    )
    assert main(["install", "openems", "--python", str(interpreter)]) == 0
    assert _optional._solver(root, check=True)["python"] == str(interpreter)
