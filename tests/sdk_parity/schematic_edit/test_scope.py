from pathlib import Path
from runpy import run_path

import pytest
from easyeda_powertoys import EasyEDADesign


def test_scope_and_identity(tmp_path):
    fixture = run_path(str(Path(__file__).parents[2] / "test_schematic.py"))["fixture"]
    d = EasyEDADesign.from_file(fixture(tmp_path))
    fork = d.fork()
    sym = d.schematic_instances()[1].view.symbols[0]
    sym.upsert_property("Review", "unit")
    (action,) = d.diff(fork)
    row = action["after"]
    scope = (row["instance"], row["owner"]["id"], row["key"])
    with pytest.raises(PermissionError, match="Review"):
        d.save_copy(
            tmp_path / "output",
            client=None,
            expected_digest=d.version,
            allow_schematic=[],
        )
    with pytest.raises(ValueError, match="client"):
        d.save_copy(
            tmp_path / "output",
            client=None,
            expected_digest=d.version,
            allow_schematic=[scope],
        )
    assert not fork.updates() and not (tmp_path / "output").exists()
