import pytest
from easyeda_powertoys.electrical import pour_rules


@pytest.fixture
def settings():
    safe = {
        "unit": "mm",
        "status": 0,
        "isSetDefault": True,
        "row": ["Track", "Copper/Plane Zone", "Hole"],
        "column": ["Track", "Copper/Plane Zone"],
        "tables": {"1": {"status": 1, "content": [[0.16], [0.18, 0.19], [0.21, 0.22]]}},
    }
    direct = {
        "unit": "mm",
        "isSetDefault": True,
        "form": {
            k: {"status": 1, "data": {"1": {"connectMode": i}}}
            for i, k in enumerate(["singleLayerPadModel", "multiLayerPadModel"])
        },
    }
    return {
        "configuration": {
            "config": {
                "Spacing": {"Safe Spacing": {"base": safe}},
                "Plane": {"Copper Zone": {"all": direct}},
            }
        },
        "net": [
            {
                "type": "net",
                "name": "GND",
                "Safe Spacing": "default",
                "Copper Zone": "default",
            }
        ],
        "region": [],
        "net_by_net": {"Safe Spacing": []},
    }


def test_pro_clearance_uses_host_labels_and_triangular_matrix(settings):
    result = pour_rules(settings, "GND")
    assert result["spacing_mm"] == {
        "Track": 0.18,
        "Copper/Plane Zone": 0.19,
        "Hole": 0.22,
    }
    assert result["pad_connection"] == {"single": "DIVERGENCE", "multi": "DIRECT"}
    result["spacing_mm"].clear()
    assert pour_rules(settings, "GND")["spacing_mm"]["Track"] == 0.18


@pytest.mark.parametrize(
    "case",
    [
        "ambiguous",
        "missing",
        "selector",
        "table",
        "unit",
        "class",
        "custom",
        "region",
        "disabled",
        "unknown",
    ],
)
def test_unresolved_pour_rules(settings, case):
    safe = settings["configuration"]["config"]["Spacing"]["Safe Spacing"]["base"]
    if case == "ambiguous":
        settings["net"] *= 2
    if case == "missing":
        settings["net"] = []
    if case == "selector":
        settings["net_by_net"]["Safe Spacing"] = [{}]
    if case == "table":
        safe["tables"]["1"]["content"][-1].pop()
    if case == "unit":
        safe["unit"] = "inch"
    if case == "class":
        settings["net"].append({"type": "netClass", "name": "x"})
    if case == "custom":
        settings["net"][0]["Copper Safe Spacing"] = "special"
    if case == "region":
        settings["region"] = [{}]
    if case == "disabled":
        safe["tables"]["1"]["status"] = 0
    if case == "unknown":
        settings["configuration"]["config"]["Plane"]["Copper Zone"]["all"]["form"][
            "singleLayerPadModel"
        ]["data"]["1"]["connectMode"] = 99
    with pytest.raises(ValueError):
        pour_rules(settings, "GND")


def test_native_outline_omits_diagonal_but_hole_includes_outline(settings):
    safe = settings["configuration"]["config"]["Spacing"]["Safe Spacing"]["base"]
    safe["column"].append("Board Outline")
    safe["row"].insert(-1, "Board Outline")
    safe["tables"]["1"]["content"][-1:] = [[0.2, 0.25], [0.21, 0.22, 0.23]]
    assert pour_rules(settings, "GND")["spacing_mm"]["Board Outline"] == 0.25


def test_spacing_table_exposes_different_hole_and_pad_distances(settings):
    from easyeda_powertoys.electrical import spacing_table

    result = spacing_table(settings, "GND")
    assert result["rule"] == "base"
    assert result["mm"]["Track"] == {
        "Track": 0.16,
        "Hole": 0.21,
        "Copper/Plane Zone": 0.18,
    }
    assert result["mm"]["Hole"] == {"Track": 0.21, "Copper/Plane Zone": 0.22}
    assert (
        result["mm"]["Copper/Plane Zone"] == pour_rules(settings, "GND")["spacing_mm"]
    )
    settings["region"].append({})
    with pytest.raises(ValueError):
        spacing_table(settings, "GND")
