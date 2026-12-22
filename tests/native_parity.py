"""Run against an installed SDK and a release executable. No desktop required."""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import compact, decode


def capture(command, manifest, args, status):
    result = subprocess.run(
        [command, "native-index", "--path", manifest, *args],
        check=False, capture_output=True, timeout=30, env={"PATH": "", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert result.returncode == status, result
    if status == 2:
        assert result.stderr and not result.stdout
        return
    assert not result.stderr, result
    value = decode(result.stdout)
    if status == 1:
        assert value["error"]["message"]
        return value["error"]["code"]
    return json.dumps(value, sort_keys=True, allow_nan=False)


def verify(rust, path, *args, status=0):
    python = Path(sys.executable).with_name("easyeda-powertoys")
    expected = capture(python, path, args, status)
    assert capture(rust, path, args, status) == expected, (path, args)
    return json.loads(expected) if status == 0 else expected


def check_files(path):
    return {
        str(p.relative_to(path.parent)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in path.parent.rglob("*") if p.is_file()
    }


def synthetic(rust, root):
    path = root / "demo.eprj3"
    assert verify(rust, path, status=1) == "FILESYSTEM_ERROR"
    verify(rust, path, "--net", status=2)
    path.write_text(compact({"profile": {
        "boards": {"b": {"uuid": "b", "title": "Demo"}},
        "pcbs": {"p": {"uuid": "p", "board": "b"}},
    }}))
    rows = [
        ("DOCHEAD", None, {"docType": "FOOTPRINT", "uuid": "f"}),
        ("PAD", "a", {"num": "1"}),
        ("PAD", "b", {"num": "1"}),
        ("DOCHEAD", None, {"docType": "PCB", "uuid": "p"}),
        ("COMPONENT", "c", {}),
        ("ATTR", "d", {"parentId": "c", "key": "Designator", "value": "U1"}),
        ("ATTR", "f", {"parentId": "c", "key": "Footprint", "value": "f"}),
        ("NET", compact(["NET", "N"]), {"retLine": True}),
        ("FUTURE", "||", {"netName": "N"}),
        ("FUTURE", "||", None),
        ("UNKNOWN", None, {"netName": "N"}),
    ]
    for pad in "ab":
        rows.append(("PAD_NET", compact(["PAD_NET", "c", "1", pad]), {"padNet": "N"}))
    pcb = root / "⚡.epcb2"
    pcb.write_bytes("\r\n".join(
        compact({"type": kind, **({"id": key} if key else {})}) + "||"
        + (compact(body) + "|" if body is not None else "")
        for kind, key, body in rows
    ).encode("utf-8-sig"))
    files = check_files(path)
    assert verify(rust, path)["files"] == files
    network = verify(rust, path, "--net", "N")
    assert [(p["pin"], p["pad"]) for p in network["pins"]] == [("1", "a"), ("1", "b")]
    assert [r["line"] for r in network["copper"]] == [11]
    assert check_files(path) == files
    link = root.parent / "alias.eprj3"
    link.symlink_to(path)
    assert verify(rust, link, status=1) == "INVALID_PROJECT"
    for bad in ('{"profile":[]}', '{"profile":{"boards":[]}}', '{"profile":{},"profile":{}}'):
        path.write_text(bad)
        assert verify(rust, path, status=1) == "INVALID_PROJECT"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument("manifests", type=Path, nargs="*")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "demo"
        root.mkdir()
        synthetic(args.binary, root)
    for path in args.manifests:
        files = check_files(path)
        summary = verify(args.binary, path)
        assert summary["files"] == files
        for board in Project.read(path).boards.values():
            if len(board.pcbs) == 1:
                names = [decode(a.key[2])[1] for a in board.pcb.of("NET")]
                for name in dict.fromkeys(names[:2] + names[-1:]):
                    verify(args.binary, path, "--board", board.uuid, "--net", name)
        assert files == check_files(path)
        print(path.name, summary["sha256"], "ok")
