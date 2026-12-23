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
