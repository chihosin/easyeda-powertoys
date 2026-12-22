import json
from pathlib import Path

import pytest
from easyeda_powertoys._desktop import EasyEDAError
from easyeda_powertoys.circuit import build_circuit, read_spec

FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "led.json"


def test_rejects_duplicate_connection_table_entries(tmp_path):
    path = tmp_path / "ambiguous.json"
    path.write_text(
        json.dumps(json.loads(FIXTURE.read_bytes())).replace(
            '"2": {"name": "K"', '"1": {"name": "K"'
        ),
        encoding="utf-8",
    )
    with pytest.raises(EasyEDAError, match="Repeated JSON field '1'"):
        read_spec(path)


def test_validates_expected_connection_table_before_opening_project(tmp_path):
    value = json.loads(FIXTURE.read_text())
    value["components"][2]["pins"]["1"]["net"] = "A_SINGLETON"
    with pytest.raises(EasyEDAError, match="A_SINGLETON"):
        build_circuit(None, tmp_path / "missing.eprj3", target={}, spec=value)
