"""Exercise channel selection with no network or global install."""

import hashlib
import io
import json
from argparse import Namespace
from zipfile import ZipFile

import pytest
from easyeda_powertoys import _manage as manager


def build(n):
    return f"main-{n}-1-{'a' * 40}"


def args(**kwargs):
    return Namespace(
        **(
            {
                "channel": None,
                "pre": False,
                "version": None,
                "from_dir": None,
                "check": False,
            }
            | kwargs
        )
    )


def test_channel_is_inherited_and_stale_main_cannot_replace_newer(
    tmp_path, monkeypatch
):
    root = tmp_path
    current = root / "versions" / build(4)
    current.mkdir(parents=True)
    (root / "current").symlink_to(current)
    monkeypatch.setattr(manager, "_main_index", lambda: (build(3), "f" * 64))
    monkeypatch.setattr(manager, "_plan", lambda args: ("0.5.3", {}, {}))
    assert not manager._install(root, None, args(check=True))["newer"]
    assert not manager._install(root, None, args())["newer"]
    assert manager._install(root, None, args(channel="stable", check=True))["newer"]
    assert (root / "current").resolve() == current
    monkeypatch.setattr(manager, "_main_index", lambda: (build(5), "f" * 64))
    assert manager._install(root, None, args(check=True))["newer"]


def test_invalid_main_index_and_archive(tmp_path, monkeypatch):
    release = {"tag_name": "main-builds", "prerelease": True, "draft": False}
    digest = "f" * 64
    release["body"] = f"<!-- main: {build(3)} {digest} -->"
    monkeypatch.setattr(
        manager, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(release).encode())
    )
    assert manager._main_index() == (build(3), digest)
    release["draft"] = True
    with pytest.raises(ValueError):
        manager._main_index()
    bad = io.BytesIO()
    with ZipFile(bad, "w") as z:
        z.writestr("../escape", "x")
    monkeypatch.setattr(manager, "urlopen", lambda *a, **k: io.BytesIO(bad.getvalue()))
    for sha in [digest, hashlib.sha256(bad.getvalue()).hexdigest()]:
        with pytest.raises(ValueError):
            manager._download_main(tmp_path, build(3), sha)
    assert not (tmp_path.parent / "escape").exists()


def test_switch_failure_preserves_both_links(tmp_path, monkeypatch):
    root = tmp_path
    monkeypatch.setattr(manager, "_commands", lambda root: [])
    old, active, target = [root / "versions" / n for n in ("0.5.2", "0.5.3", build(3))]
    for folder in (old, active, target):
        folder.mkdir(parents=True)
    (root / "previous").symlink_to(old)
    (root / "current").symlink_to(active)
    replace = manager._replace

    def fail(path, source):
        if path.name == "current":
            raise OSError("busy")
        replace(path, source)

    monkeypatch.setattr(manager, "_replace", fail)
    with pytest.raises(OSError):
        manager._switch(root, target, active)
    assert (root / "current").resolve() == active
    assert (root / "previous").resolve() == old


def test_prune_skips_busy_linked_and_unowned_folders(tmp_path):
    import fcntl

    versions = tmp_path / "versions"
    busy = versions / build(1)
    busy.mkdir(parents=True)
    marker = busy / ".main-lease"
    marker.touch()
    raw = json.dumps(
        {"schema": 1, "version": "0.5.3", "packages": {}, "id": busy.name}
    ).encode()
    (busy / "manifest.json").write_bytes(raw)
    (busy / "SHA256SUMS").write_text(
        json.dumps({"manifest.json": hashlib.sha256(raw).hexdigest()})
    )
    other = tmp_path / "unrelated"
    other.mkdir()
    (versions / build(2)).symlink_to(other)
    (versions / build(3)).mkdir()
    with marker.open("rb") as handle:
        fcntl.flock(handle, fcntl.LOCK_SH)
        manager._prune_main(tmp_path, set())
        assert busy.exists()
    manager._prune_main(tmp_path, set())
    assert not busy.exists()
    assert other.exists() and (versions / build(2)).is_symlink()
    assert (versions / build(3)).is_dir()


def test_incomplete_main_does_not_replace_active_stable(tmp_path, monkeypatch):
    root = tmp_path / "profile"
    current = root / "versions/0.5.3"
    current.mkdir(parents=True)
    (root / "current").symlink_to(current)
    source = tmp_path / "incoming"
    source.mkdir()
    (source / "manifest.json").write_text(json.dumps({"id": build(1)}))
    monkeypatch.setattr(manager, "_plan", lambda args: ("0.5.3", {}, {}))
    with pytest.raises(ValueError, match="checksum"):
        manager._install(root, None, args(from_dir=source))
    assert (root / "current").resolve() == current
    assert not (root / "previous").exists()
    assert list((root / "versions").iterdir()) == [current]
