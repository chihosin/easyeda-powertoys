"""Check a pinned external SDK evidence inventory without invoking the editor."""

import argparse
import hashlib
import json
from pathlib import Path

from easyeda_powertoys import __version__

REQUIRED = {"inputs", "tests", "real", "failure", "performance", "report"}


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate field {key}")
        result[key] = value
    return result


def verify_files(root: Path, files: dict):
    if not isinstance(files, dict) or not files:
        raise ValueError("Missing inventory")
    base = root.resolve(strict=True)
    for key, expected in files.items():
        name = Path(key)
        if (
            not name.parts
            or name.is_absolute()
            or ".." in name.parts
            or name.as_posix() != key
            or "\\" in key
        ):
            raise ValueError(f"Invalid relative path {key}")
        path = base
        for part in name.parts:
            path /= part
            if path.is_symlink():
                raise ValueError(f"Unexpected symlink {key}")
        if not path.is_file() or not path.resolve().is_relative_to(base):
            raise ValueError(f"Missing or unauthorized file {key}")
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Changed file {key}")


def verify(body: bytes, pin: str, root: Path, upstream: Path) -> dict:
    """Use trusted roots and a separately recorded digest, never paths from the run."""
    if hashlib.sha256(body).hexdigest() != pin:
        raise ValueError("Evidence inventory changed")
    record = json.loads(body, object_pairs_hook=unique)
    if record["schema"] != "sdk-qualification/1" or record["version"] != __version__:
        raise ValueError("Unexpected schema or SDK version")
    verify_files(upstream, record["upstream"])
    verify_files(root, record["files"])
    units = record["units"]
    if set(units) != {f"SDK{i:02d}" for i in range(20)}:
        raise ValueError("Unexpected unit set")
    pending = {}
    for name, unit in units.items():
        evidence = unit["evidence"]
        if set(evidence) != REQUIRED:
            raise ValueError(f"Incomplete categories for {name}")
        for category, paths in evidence.items():
            if (
                not isinstance(paths, list)
                or not paths
                or any(path not in record["files"] for path in paths)
            ):
                raise ValueError(f"Missing {name} {category} evidence")
        reasons = unit["remaining"]
        if not isinstance(reasons, list) or not all(
            isinstance(item, str) and item.strip() for item in reasons
        ):
            raise ValueError(f"Invalid scope for {name}")
        if unit["status"] != ("partial" if reasons else "verified"):
            raise ValueError(f"Conflicting disposition for {name}")
        if reasons:
            pending[name] = reasons
    return {"complete": not pending, "pending": pending, "files": len(record["files"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("inventory", "root", "upstream"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    result = verify(args.inventory.read_bytes(), args.sha256, args.root, args.upstream)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["complete"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
