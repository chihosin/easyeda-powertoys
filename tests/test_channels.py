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
                "refresh": False,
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
    monkeypatch.setattr(
        manager,
        "_discover",
        lambda root, channel, args: (
            (build(3), "f" * 64) if channel == "main" else ("0.5.3", {}, {})
        ),
    )
    assert not manager._install(root, None, args(check=True))["newer"]
    assert not manager._install(root, None, args())["newer"]
    assert manager._install(root, None, args(channel="stable", check=True))["newer"]
    assert (root / "current").resolve() == current
    monkeypatch.setattr(manager, "_discover", lambda *a: (build(5), "f" * 64))
    assert manager._install(root, None, args(check=True))["newer"]


def test_invalid_main_index_and_archive(tmp_path, monkeypatch):
    digest = "f" * 64
    index = {"schema": 1, "id": build(3), "sha256": digest}
    assert manager._main_index(json.dumps(index)) == (build(3), digest)
    for invalid in [
        {"draft": True},
        dict(index, id="../main"),
        dict(index, sha256="bad"),
        dict(index, schema=2),
    ]:
        with pytest.raises(ValueError):
            manager._main_index(json.dumps(invalid))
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


def sums(label):
    files = [
        name.replace("-", "_") + f"-{label}-py3-none-any.whl" for name in manager.WHEELS
    ]
    return "".join(
        "b" * 64 + "  " + name + "\n"
        for name in [*files, "constraints.txt", "install.ps1"]
    ).encode()


@pytest.mark.parametrize("channel", ["stable", "main"])
def test_static_discovery_cache_and_failure(tmp_path, monkeypatch, channel):
    from urllib.error import HTTPError

    monkeypatch.setattr(manager, "_root", lambda: tmp_path)
    current = tmp_path / "versions" / (build(2) if channel == "main" else "0.5.4")
    current.mkdir(parents=True)
    (tmp_path / "current").symlink_to(current)
    body = (
        json.dumps({"schema": 1, "id": build(2), "sha256": "a" * 64}).encode()
        if channel == "main"
        else sums("0.5.4")
    )
    calls = []

    def fetch(url, timeout):
        calls.append(url)
        assert url == (
            f"https://raw.githubusercontent.com/{manager.REPO}/channels/main.json"
            if channel == "main"
            else f"https://github.com/{manager.REPO}/releases/latest/download/SHA256SUMS"
        )
        if isinstance(body, int):
            raise HTTPError(url, body, "unavailable", {}, None)
        return io.BytesIO(body)

    monkeypatch.setattr(manager, "urlopen", fetch)
    assert not manager._install(tmp_path, None, args(check=True))["newer"]
    assert not manager._install(tmp_path, None, args())["newer"]
    assert len(calls) == 1
    assert not manager._install(tmp_path, None, args(refresh=True))["newer"]
    assert len(calls) == 2
    cache = tmp_path / f"{channel}.index"
    manager.os.utime(cache, (0, 0))
    body = 403
    with pytest.raises(ValueError, match="403.*0.5.4|403.*main-2"):
        manager._install(tmp_path, None, args())
    assert len(calls) == 3
    body = 429
    with pytest.raises(ValueError, match="429"):
        manager._install(tmp_path, None, args(channel=channel))
    assert len(calls) == 4
    body = b"{}"
    with pytest.raises(ValueError):
        manager._install(tmp_path, None, args(refresh=True))
    assert (tmp_path / "current").resolve() == current
    assert not (tmp_path / "previous").exists()


def test_stable_discovery_rejects_rc_and_retries_transient_errors(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(manager, "_root", lambda: tmp_path)
    replies = iter([TimeoutError(), sums("0.5.4rc1"), sums("0.5.4")])

    def fetch(url, timeout):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(reply)

    monkeypatch.setattr(manager, "urlopen", fetch)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    with pytest.raises(ValueError):
        manager._install(tmp_path, None, args(check=True))
    assert manager._install(tmp_path, None, args(check=True))["available"] == "0.5.4"
