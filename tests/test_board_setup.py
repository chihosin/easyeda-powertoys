"""Check the input constraints for the reusable LED PCB setup."""

import json
from pathlib import Path

import pytest
from easyeda_powertoys._desktop import EasyEDAError
from easyeda_powertoys.board_setup import _observations, _validate, read_board_setup

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "led-board.json"


def test_example_uses_lcsc_and_electrical_identity():
    value = read_board_setup(EXAMPLE)
    parts = {part["ref"]: part for part in value["components"]}
    assert parts["J1"]["locked"]
    assert parts["D1"]["side"] == "bottom"
    assert parts["D1"]["pins"] == {"1": "LED_A", "2": "GND"}
    assert value["protected"]["from"]["ref"] == "J1"
    assert value["protected"]["to"]["ref"] == "R1"


def test_protected_cross_layer_route_must_use_declared_net():
    value = read_board_setup(EXAMPLE)
    value["protected"]["from"]["pin"] = "3"
    with pytest.raises(EasyEDAError, match="endpoint must be on its declared net"):
        _validate(value)

    value = read_board_setup(EXAMPLE)
    value["protected"]["from"]["side"] = "top"
    with pytest.raises(EasyEDAError, match="opposite sides"):
        _validate(value)


def test_mechanical_drill_must_fit_the_outline():
    value = read_board_setup(EXAMPLE)
    value["mount_hole"]["center"] = [100, 20]
    with pytest.raises(EasyEDAError, match="Mounting hole must fit"):
        _validate(value)


def test_duplicate_keys_are_rejected_before_native_access(tmp_path):
    malformed = tmp_path / "setup.json"
    text = json.dumps(read_board_setup(EXAMPLE))
    malformed.write_text(text.replace('"width": 12', '"width": 12,"width": 6'))
    with pytest.raises(EasyEDAError, match="Duplicate field 'width'"):
        read_board_setup(malformed)


def test_persisted_geometry_accepts_editor_float_roundoff_only():
    memory = {
        "geometry": {"paths": [["ARC", 50.504270682158506]]},
        "y": 580.0000000000001,
    }
    disk = {"geometry": {"paths": [["ARC", 50.50427068215845]]}, "y": 580}
    assert _observations(memory) == _observations(disk)
    assert _observations(memory) != _observations(disk | {"y": 580.01})
