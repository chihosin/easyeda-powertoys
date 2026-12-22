import json
from dataclasses import replace

import pytest
from easyeda_powertoys import Project
from easyeda_powertoys.fab import FabView, Item
from easyeda_powertoys.fab.bake import _path, _same_stroke, bake, clean
from easyeda_powertoys.fab.paths import Pose, Vertex, native_path
from easyeda_powertoys.fab.virtual import KEYS, _passive


def test_cathode_and_pin_one_are_distinct():
    assert len(set(KEYS)) == len(KEYS) == 17
    pins = {"1": (1, 0), "2": (5, 0)}
    left = _passive("D", pins, {"1": "K"}, None)
    right = _passive("D", pins, {"2": "K"}, None)
    assert left[1][0].x < 3 < right[1][0].x
    assert _passive("D", pins, {}, None) is None
    assert _passive("D", pins, {}, "1") == left
    assert len(_passive("C", pins, {"1": "+"}, None)) == 6
    assert len(_passive("C", pins, {}, None)) == 4
    assert _passive("L", pins, {}, None)[0][2].angle == 180
    with pytest.raises(ValueError):
        _passive("R", pins, {}, "1")


@pytest.mark.parametrize("layer", [1, 2])
def test_local_coordinates_and_reversed_winding(layer):
    pose = Pose(3.81, 5.08, -37, layer == 2)
    points = [pose.point(1, 2), pose.point(4, 5, 90), pose.point(1, 2)]
    raw = _path(points, {"x": 150, "y": -200, "angle": -37, "layerId": layer})
    assert _same_stroke(native_path(raw, pose), points)
    other = [
        points[0],
        Vertex(*points[1][:2]),
        Vertex(*points[2][:2], -points[1].angle),
    ]
    assert _same_stroke(other, points)
    other[1] = Vertex(other[1].x + 0.0001, other[1].y)
    assert not _same_stroke(other, points)


def test_only_exact_tool_records_can_be_removed(tmp_path):
    root = tmp_path / "board"
    root.mkdir()
    f = root / "seed.eprj3"
    f.write_text(
        json.dumps(
            {
                "profile": {
                    "boards": {"B": {"uuid": "B", "title": "board"}},
                    "pcbs": {"P": {"uuid": "P", "board": "B"}},
                }
            }
        )
    )
    data = root / "b.epcb2"
    data.write_bytes(
        b'{"type":"DOCHEAD"}||{"docType":"PCB","uuid":"P"}|\r\n'
        b'{"type":"LAYER","id":"[\\"LAYER\\",9]"}||{"use":true,"locked":false,"layerType":"TOP_ASSEMBLY"}|\r\n'
        b'{"type":"POLY","id":"emv101aaaaaaaaaaaaaaaaaaaaaa"}||{"layerId":9,"netName":"","zIndex":1}|\r\n'
        b'{"type":"LINE","id":"user"}||{"layerId":1,"netName":"PIN1_TOP"}'
    )
    before = data.read_bytes()
    view = FabView(
        {
            "PIN1_TOP": [
                Item("R1/p", "virtual", ((Vertex(0, 0), Vertex(3, 2)),), 0.1, False)
            ]
        }
    )
    edit = bake(Project.read(f), None, view, ["PIN1_TOP"])
    data.write_bytes(edit.members[data.name])
    project = Project.read(f)
    assert not bake(project, None, view, ["PIN1_TOP"]).members
    receipt = {**edit.preview(), "result": project.digest}
    with pytest.raises(ValueError, match="unowned"):
        clean(
            project,
            {**receipt, "objects": {"emv101aaaaaaaaaaaaaaaaaaaaaa": "PIN1_TOP"}},
        )
    with pytest.raises(ValueError, match="Stale"):
        clean(project, {**receipt, "result": "outdated"})
    assert clean(project, receipt).members[data.name] == before
    view.layers["PIN1_TOP"][0] = replace(view.layers["PIN1_TOP"][0], width=0.2)
    with pytest.raises(ValueError, match="older"):
        bake(project, None, view, ["PIN1_TOP"])
    data.write_bytes(data.read_bytes().replace(b'"width":3.', b'"width":5.'))
    project = Project.read(f)
    with pytest.raises(ValueError, match="unowned"):
        clean(project, {**receipt, "result": project.digest})


def test_drawing_write_requires_matching_local_client(tmp_path):
    from types import SimpleNamespace

    from easyeda_powertoys.fab.bake import Drawing

    edit = Drawing(None, "P", {}, [], set(), {})
    for mode, matched in (("ONLINE", True), ("HALF_OFFLINE", False)):
        client = SimpleNamespace(
            doctor=lambda mode=mode, matched=matched, **_: {
                "mode": mode,
                "bridge": {"connected": True, "versionMatch": matched},
            }
        )
        with pytest.raises(ValueError, match="HALF_OFFLINE"):
            edit.write_copy(tmp_path / "denied", client=client)
        assert not (tmp_path / "denied").exists()
