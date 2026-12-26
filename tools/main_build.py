"""Assemble an isolated, uniquely named Main snapshot from this CI run."""

import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import release


def snapshot(assets, output, label):
    if not re.fullmatch(r"main-[1-9][0-9]*-[1-9][0-9]*-[0-9a-f]{40}", label):
        raise ValueError("Invalid Main build")
    if release.checksums(assets) != (assets / "SHA256SUMS").read_text():
        raise ValueError("Invalid candidate checksums")
    packages = release.versions()
    manifest = {
        "schema": 1,
        "id": label,
        "version": packages[release.SDK],
        "packages": packages,
        "built_at": datetime.now(UTC).isoformat(),
    }
    (assets / "manifest.json").write_text(json.dumps(manifest, indent=2))
    (assets / "SHA256SUMS").write_text(release.checksums(assets))
    output.mkdir()
    with ZipFile(output / (label + ".zip"), "x", compression=ZIP_DEFLATED) as archive:
        for file in sorted(assets.iterdir()):
            archive.write(file, file.name)


if __name__ == "__main__":
    snapshot(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
