"""Versioned, self-contained stage directories."""

import hashlib
import json
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from easyeda_powertoys.transaction import publish_directory


def encoded(data):
    return json.dumps(
        data, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode()


def digest(data):
    return hashlib.sha256(encoded(data)).hexdigest()


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return result


def load(path):
    data = json.loads(Path(path).read_bytes(), object_pairs_hook=unique)
    encoded(data)
    if not isinstance(data, dict):
        raise TypeError("Expected a JSON object")
    return data


def seal(path, kind, **data):
    body = dict(schema=f"easyeda-openems/{kind}/1", **data)
    body["sha256"] = digest(body)
    path.write_bytes(encoded(body))
    return body


def verify(path, kind):
    if path.is_symlink():
        raise ValueError("Linked input")
    obj = load(path)
    checksum = obj.pop("sha256", None)
    if obj.get("schema") != f"easyeda-openems/{kind}/1" or digest(obj) != checksum:
        raise ValueError(f"Invalid {kind} schema or digest")
    obj["sha256"] = checksum
    return obj


def manifest(folder, exclude):
    out = {}
    for p in sorted(folder.rglob("*")):
        if p.is_symlink() or not (p.is_dir() or p.is_file()):
            raise ValueError("Unexpected linked or special file")
        if p.is_file() and p != folder / exclude:
            with p.open("rb") as src:
                out[p.relative_to(folder).as_posix()] = hashlib.file_digest(
                    src, "sha256"
                ).hexdigest()
    return out


@contextmanager
def stage(out, *inputs):
    out = Path(out)
    dest = out.resolve()
    if any(
        next(ancestor.glob("*.eprj3"), None) is not None for ancestor in dest.parents
    ):
        raise ValueError("Never write into a project directory")
    if (
        out.is_symlink()
        or dest.exists()
        or any(dest.is_relative_to(Path(p).resolve()) for p in inputs)
    ):
        raise ValueError("Use a fresh directory outside the inputs")
    folder = Path(tempfile.mkdtemp(prefix=".ems-", dir=dest.parent))
    try:
        yield folder
        publish_directory(folder, dest)
    finally:
        if folder.exists():
            shutil.rmtree(folder)
