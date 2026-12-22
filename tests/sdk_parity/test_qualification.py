"""A clean build and a signed-off external scope are separate outcomes."""

import json
from hashlib import sha256
from pathlib import Path
from runpy import run_path

import pytest
from easyeda_powertoys import __version__

gate = run_path(str(Path(__file__).with_name("qualification.py")))


def sha(data):
    return sha256(data).hexdigest()


@pytest.fixture
def freeze(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "upstream").write_bytes(b"reference")
    (inputs / "probe").write_bytes(b"observed")
    return {
        "schema": "sdk-qualification/1",
        "version": __version__,
        "upstream": {"upstream": sha(b"reference")},
        "files": {"probe": sha(b"observed")},
        "units": {
            f"SDK{i:02d}": {
                "status": "verified",
                "evidence": {k: ["probe"] for k in gate["REQUIRED"]},
                "remaining": [],
            }
            for i in range(20)
        },
    }


def check(tmp_path, record, pin=None):
    body = json.dumps(record).encode()
    return gate["verify"](
        body, pin or sha(body), tmp_path / "inputs", tmp_path / "inputs"
    )


def test_separate_partial_scope(tmp_path, freeze):
    assert check(tmp_path, freeze)["complete"]
    row = freeze["units"]["SDK19"]
    row.update(status="partial", remaining=["other platform"])
    assert check(tmp_path, freeze)["pending"] == {"SDK19": ["other platform"]}
    row["status"] = "verified"
    with pytest.raises(ValueError):
        check(tmp_path, freeze)


@pytest.mark.parametrize(
    "fault",
    [
        "version",
        "reference",
        "removed",
        "unit",
        "missing",
        "tampered",
        "pin",
        "empty",
        "unknown",
        "escape",
        "absolute",
        "symlink",
        "dirlink",
    ],
)
def test_invalid_evidence(tmp_path, freeze, fault):
    root = tmp_path / "inputs"
    row = freeze["units"]["SDK00"]
    pin = None
    if fault == "version":
        freeze["version"] += "x"
    elif fault == "reference":
        (root / "upstream").write_bytes(b"changed")
    elif fault == "removed":
        (root / "probe").unlink()
    elif fault == "unit":
        del freeze["units"]["SDK18"]
    elif fault == "missing":
        del row["evidence"]["tests"]
    elif fault == "tampered":
        (root / "probe").write_bytes(b"changed")
    elif fault == "pin":
        pin = "0" * 64
    elif fault == "empty":
        row["evidence"]["tests"] = []
    elif fault == "unknown":
        row["evidence"]["tests"] = ["unindexed"]
    else:
        outer = tmp_path / "outside"
        outer.write_bytes(b"observed")
        (root / "link").symlink_to(outer)
        (root / "alias").symlink_to(root, target_is_directory=True)
        name = {
            "escape": "../outside",
            "absolute": str(outer),
            "symlink": "link",
            "dirlink": "alias/probe",
        }[fault]
        freeze["files"][name] = sha(b"observed")
        row["evidence"]["tests"] = [name]
    with pytest.raises((ValueError, OSError)):
        check(tmp_path, freeze, pin)
