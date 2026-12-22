"""K3 collect observations. Real inputs and the frozen import script stay external."""

import ast
import math
from copy import deepcopy

import pytest


def check_entry(source: str, candidate: str, *, native: bool) -> None:
    """Only the public package import on line 15 may change."""
    lines = source.splitlines(keepends=True)
    assert lines[14] == "from kicad_monkey import KiCadPcb, KiCadSchematic\n"
    if native:
        lines[14] = (
            "from easyeda_powertoys import EasyEDAPcb as KiCadPcb, "
            "EasyEDASchematic as KiCadSchematic\n"
        )
    expected = "".join(lines)
    assert ast.dump(ast.parse(candidate)) == ast.dump(ast.parse(expected))
    assert candidate == expected


def compare_observations(expected, observed, path="collect"):
    """Compare each revision with its own independent reading of saved records."""
    if isinstance(expected, dict):
        assert isinstance(observed, dict), path
        assert expected.keys() == observed.keys(), (
            path,
            expected.keys() ^ observed.keys(),
        )
        for key, value in expected.items():
            compare_observations(value, observed[key], f"{path}.{key}")
    elif isinstance(expected, list):
        assert isinstance(observed, list) and len(expected) == len(observed), path
        # Native row order and internal library order may differ. Keep duplicates.
        if path.endswith((".pads", ".pours", ".outline", ".tracks", ".vias")):
            expected, observed = sorted(expected), sorted(observed)
        for index, (a, b) in enumerate(zip(expected, observed, strict=True)):
            compare_observations(a, b, f"{path}[{index}]")
    elif isinstance(expected, float):
        assert type(observed) in (int, float) and math.isclose(
            expected, observed, rel_tol=0, abs_tol=1e-9
        ), (path, expected, observed)
    else:
        assert (
            isinstance(observed, bool) == isinstance(expected, bool)
            and expected == observed
        ), (path, expected, observed)


def test_collect_drift_and_alias_target():
    original = (
        "\n" * 14
        + "from kicad_monkey import KiCadPcb, KiCadSchematic\nrequire(ok, 'gate')\n"
    )
    candidate = (
        "\n" * 14
        + "from easyeda_powertoys import EasyEDAPcb as KiCadPcb, EasyEDASchematic as KiCadSchematic\nrequire(ok, 'gate')\n"
    )
    check_entry(original, candidate, native=True)
    for bad in (
        candidate.replace("EasyEDAPcb", "Other"),
        candidate.replace("ok", "True"),
        candidate.split("require")[0],
    ):
        with pytest.raises(AssertionError):
            check_entry(original, bad, native=True)


@pytest.mark.parametrize(
    "path", ["layers", "pads", "outline", "locked", "dnp", "RF_MAIN"]
)
def test_collect_reports_mismatched_field(path):
    original = {
        "layers": ["F.Cu", "B.Cu"],
        "fps": {
            "J1": {
                "pads": [["", ""], ["", ""], ["1", "RF_MAIN"]],
                "locked": True,
                "dnp": False,
            }
        },
        "outline": [["L", 0.0, 0.0, 1.0, 1.0]],
        "nets": {"RF_MAIN": [["J1", "1"]]},
    }
    changed = deepcopy(original)
    fp = changed["fps"]["J1"]
    fp["pads"].reverse()
    compare_observations(original, changed)
    if path == "layers":
        changed["layers"][0] = "In1.Cu"
    elif path == "pads":
        fp["pads"].pop()
    elif path == "outline":
        changed["outline"][0][3] += 0.01
    elif path == "RF_MAIN":
        changed["nets"]["RF_MAIN"][0][1] = "2"
    else:
        fp[path] = not fp[path]
    with pytest.raises(AssertionError, match=path):
        compare_observations(original, changed)
