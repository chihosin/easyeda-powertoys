from copy import deepcopy

import pytest
from easyeda_powertoys import EasyEDAError
from easyeda_powertoys.dangling import scan_dangling
from easyeda_powertoys.route_checks import verify_route


def line(net, start, end, layer=1):
    return {
        "Net": net,
        "StartX": start,
        "EndX": end,
        "StartY": 0,
        "EndY": 0,
        "Layer": layer,
        "LineWidth": 10,
        "PrimitiveLock": net == "KEEP",
        "PrimitiveId": f"{net}-{start}",
    }


def boards():
    before = {
        "pads": [
            {"PrimitiveId": n, "Net": "SIG", "Layer": 1, "X": x, "Y": 0}
            for n, x in [("a", 0), ("b", 10)]
        ],
        "components": [],
        "lines": [line("KEEP", 20, 30)],
        "vias": [
            {
                "Net": "KEEP",
                "X": 30,
                "Y": 0,
                "Diameter": 32,
                "HoleDiameter": 16,
                "ViaType": 0,
                "PrimitiveLock": True,
            }
        ],
        "stackup": {
            "layers": [
                {"kind": "copper", "layerId": 1},
                {"kind": "copper", "layerId": 2},
            ]
        },
        "outline": [
            {"Layer": 11, "path": [-50, -50, "L", -50, 50, 60, 50, 60, -50, -50, -50]}
        ],
        "rules": {"fixture": True},
        "unsupported": {},
        "ratlines": [{"net": "SIG", "startId": "a", "endId": "b"}],
        "drc": {
            "state": "failed",
            "totalCount": 1,
            "failedItems": 0,
            "violations": [{"rule": "airwire"}],
            "groups": [
                {"name": g}
                for g in (
                    "Connection Error",
                    "Clearance Error",
                    "Netlist Error",
                    "Physical Error",
                )
            ],
        },
    }
    after = deepcopy(before)
    after["lines"].extend([line("SIG", 0, 4), line("SIG", 4, 10)])
    after["ratlines"] = []
    after["drc"].update(state="passed", totalCount=0, violations=[])
    return before, after


def test_reopened_route_with_connected_editable_copper():
    before, after = boards()
    proof = verify_route(before, after, "SIG")
    assert proof["pads"] == ["a", "b"] and len(proof["added_lines"]) == 2


@pytest.mark.parametrize(
    "damage",
    [
        "gap",
        "missing_lock",
        "stacked_via",
        "partial_drc",
        "lost_group",
        "altered_rules",
        "collapsed_outline",
    ],
)
def test_zero_ratlines_cannot_mask_damage(damage):
    before, after = boards()
    if damage == "gap":
        after["lines"][-1]["StartX"] = 5
    elif damage == "missing_lock":
        after["lines"][0]["PrimitiveLock"] = False
    elif damage == "stacked_via":
        after["vias"].append({**after["vias"][0], "Diameter": 24, "HoleDiameter": 12})
    elif damage == "partial_drc":
        after["drc"]["failedItems"] = 1
    elif damage == "lost_group":
        after["drc"]["groups"].pop()
    elif damage == "collapsed_outline":
        before["outline"] = after["outline"] = [
            {"Layer": 11, "path": [0, 0, "L", 50, 50, 0, 0]}
        ]
    else:
        after["rules"] = {}
    with pytest.raises(EasyEDAError):
        verify_route(before, after, "SIG")


def test_dangling_tee_ignores_a_duplicate_and_wrong_net_or_layer():
    _, board = boards()
    leg = {
        **line("SIG", 4, 4),
        "EndY": 25,
        "PrimitiveId": "leg",
    }
    board["lines"] = [
        line("SIG", 0, 10),
        leg,
        {**leg, "StartY": 25, "EndY": 0, "PrimitiveId": "leg-copy"},
        {**line("OTHER", 4, 12), "StartY": 25, "EndY": 25},
        {**line("SIG", 4, 12, 2), "StartY": 25, "EndY": 25},
    ]
    for pad in board["pads"]:
        pad.update(Pad=["ELLIPSE", 4, 4], Rotation=0)
    result = scan_dangling(board)
    assert result["status"] == "complete" and result["checked_lines"] == 5
    assert [i for i in result["issues"] if i["net"] == "SIG" and i["layer"] == 1] == [
        {
            "primitive_id": "leg",
            "net": "SIG",
            "layer": 1,
            "length_mm": 0.635,
            "open_ends_mil": [[4, 25]],
            "locked": False,
        }
    ]


def test_track_end_contacts_pad_barrel_via_and_filled_copper_but_not_pour_cutout():
    _, board = boards()
    board["lines"] = [
        line("SIG", 20, 45, 2),
        {**line("SIG", 60, 100), "StartY": 30, "EndY": 30},
        {**line("SIG", 60, 100, 2), "StartY": 30, "EndY": 30},
    ]
    board["pads"] = [
        {
            "PrimitiveId": "th",
            "Net": "SIG",
            "Layer": 12,
            "X": 15,
            "Y": 0,
            "Pad": ["RECT", 4, 14, 0],
            "Rotation": 90,
            "Metallization": True,
            "Hole": ["ROUND", 2],
        },
        {
            "PrimitiveId": "land",
            "Net": "SIG",
            "Layer": 12,
            "X": 60,
            "Y": 30,
            "Pad": ["OVAL", 8, 8],
            "Rotation": 0,
            "Metallization": True,
            "Hole": ["ROUND", 2],
        },
    ]
    board["vias"] = [
        {
            "PrimitiveId": "via",
            "Net": "SIG",
            "ViaType": 0,
            "X": 45,
            "Y": 0,
            "Diameter": 14,
        }
    ]
    outer = [9, 1, "L", 12, 1, 12, 5, 9, 5, 9, 1]
    cutout = [9.3, 2.3, "L", 9.3, 3.7, 10.7, 3.7, 10.7, 2.3, 9.3, 2.3]
    board["pours"] = [
        {"PrimitiveId": "top", "Layer": 1, "Net": "SIG"},
        {"PrimitiveId": "bottom", "Layer": 2, "Net": "SIG"},
    ]
    board["poured"] = [
        {
            "PourPrimitiveId": name,
            "Layer": layer,
            "fills": [
                {"fill": True, "width": 0, "path": paths},
            ],
        }
        for name, layer, paths in [("top", 1, [outer]), ("bottom", 2, [outer, cutout])]
    ]
    result = scan_dangling(board)
    assert result["status"] == "complete"
    assert [(i["layer"], i["open_ends_mil"]) for i in result["issues"]] == [
        (2, [[100, 30]])
    ]
    board["poured"].pop()
    result = scan_dangling(board)
    assert result["status"] == "partial" and result["checked_lines"] == 1
    assert result["uncertain_groups"] == [
        {"layer": 2, "net": "SIG", "primitive_ids": ["bottom"]}
    ]


def test_partial_reverse_copy_has_one_native_open_end():
    _, board = boards()
    for pad, x in zip(board["pads"], [0, 200], strict=True):
        pad.update(X=x, Pad=["ELLIPSE", 10, 10], Rotation=0)
    trunk = line("SIG", 0, 200)
    leg = dict(line("SIG", 100, 100), EndY=100, PrimitiveId="full")
    copy = dict(leg, StartY=100, EndY=50, LineWidth=8, PrimitiveId="partial")
    for tracks in [[trunk, leg], [copy, leg, trunk], [trunk, leg, copy]]:
        board["lines"] = tracks
        result = scan_dangling(board)
        assert result["status"] == "complete"
        assert result["checked_lines"] == len(tracks)
        assert [issue["open_ends_mil"] for issue in result["issues"]] == [[[100, 100]]]


@pytest.mark.parametrize("split", [True, False])
@pytest.mark.parametrize("end", [0, 50])
def test_scanner_matches_tip_on_two_layer_tee_and_flags_unsupported_stack(split, end):
    _, board = boards()
    for x, target in zip((0, 200), board["pads"], strict=True):
        target.update(X=x, Pad=["ELLIPSE", 8, 8], Rotation=0)
    trunk = (
        [line("SIG", 0, 100), line("SIG", 100, 200)] if split else [line("SIG", 0, 200)]
    )
    leg = dict(line("SIG", 100, 100), EndY=-100, PrimitiveId="leg")
    copy = dict(leg, StartY=-100, EndY=-end, LineWidth=6, PrimitiveId="rev")
    for extras in ([], [copy], [dict(copy, Layer=2)]):
        board["lines"] = trunk + [leg, *extras]
        before = deepcopy(board)
        r = scan_dangling(board)
        assert r["status"] == "complete"
        assert [x["open_ends_mil"] for x in r["issues"] if x["layer"] == 1] == [
            [[100, -100]]
        ]
        assert board == before
    board["stackup"]["layers"] = [
        {"kind": "copper", "layerId": k} for k in (1, 15, 16, 2)
    ]
    result = scan_dangling(board)
    assert result["status"] == "partial"
    assert result["unsupported"]["copper_layers"] == [1, 15, 16, 2]
