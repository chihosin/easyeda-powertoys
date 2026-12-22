"""Check the complete electrical identity of the two LED inputs without opening Pro."""

import json
from pathlib import Path

from easyeda_powertoys.board_setup import read_board_setup
from easyeda_powertoys.circuit import read_spec


def compare(folder: Path) -> dict:
    circuit = read_spec(folder / "led.json")
    layout = read_board_setup(folder / "led-board.json")
    expected = {
        (c["ref"], c["lcsc"], pin): detail["net"]
        for c in circuit["components"]
        for pin, detail in c["pins"].items()
    }
    actual = {
        (c["ref"], c["lcsc"], pin): net
        for c in layout["components"]
        for pin, net in c["pins"].items()
    }
    if actual != expected:
        raise ValueError(
            "The circuit and board disagree on part IDs or pin assignments."
        )
    return {
        "components": len(layout["components"]),
        "pins": len(actual),
        "nets": sorted(set(actual.values())),
        "locked": [c["ref"] for c in layout["components"] if c["locked"]],
    }


if __name__ == "__main__":
    print(json.dumps(compare(Path(__file__).resolve().parent)))
