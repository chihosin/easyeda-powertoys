"""A rejected review must leave no partially published package."""

from types import SimpleNamespace

import easyeda_powertoys as sdk
import pytest
from easyeda_cruncher import production
from easyeda_powertoys.native import seal


def test_bad_artwork_never_publishes(tmp_path, monkeypatch):
    import json

    root = tmp_path / "project"
    root.mkdir()
    path = root / "a.eprj3"
    films = tmp_path / "films"
    films.mkdir()
    for name in ("gerber.zip", "bom.csv", "placements.csv"):
        (films / name).write_bytes(b"fixture")
    (films / "receipt.json").write_text(
        json.dumps(seal({"schema": "native-films/2", "files": {}}))
    )
    check = tmp_path / "proof"
    check.write_bytes(b"fixture")
    args = SimpleNamespace(
        path=path,
        against=check,
        films=films,
        out=tmp_path / "out",
        plan=check,
        variant="pilot",
        verify=False,
    )
    monkeypatch.setattr(
        sdk.Project, "read", lambda path: SimpleNamespace(manifest=path)
    )

    def reject(*args):
        raise ValueError("Invalid copper readback, failed inside_drill")

    monkeypatch.setattr(production, "_package_files", reject)
    with pytest.raises(ValueError, match="inside_drill"):
        production.package(args)
    assert not args.out.exists()
