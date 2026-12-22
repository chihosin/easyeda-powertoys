"""Unfilled candidates are a physical screen only, never post-repour evidence."""

import json
from pathlib import Path
from runpy import run_path

import pytest
from easyeda_powertoys import Project
from easyeda_powertoys.candidate import preflight_geometry
from easyeda_powertoys.eprj3 import compact, inventory

source = run_path(str(Path(__file__).parents[2] / "test_stackup.py"))["source"]


def project(tmp_path, edit=lambda doc: None):
    doc = source()
    for name in ("GND", "VCC"):
        doc.append(({"type": "NET", "id": compact(["NET", name])}, {}))
    doc.append(
        (
            {"type": "POUR", "id": "plane"},
            {
                "layerId": 15,
                "netName": "GND",
                "path": [[10, -10, "L", 490, -10, 490, -490, 10, -490, 10, -10]],
                "pourType": {"pourType": "SOLID", "fineness": 4},
            },
        )
    )
    for uid, layer, net, x, y, u, v in [
        ("first", 1, "GND", 60, 100, 340, 100),
        ("second", 1, "GND", 30, 260, 400, 260),
        ("cross", 16, "VCC", 200, 30, 200, 150),
    ]:
        doc.append(
            (
                {"type": "LINE", "id": uid},
                {
                    "layerId": layer,
                    "netName": net,
                    "width": 8,
                    "startX": x,
                    "startY": -y,
                    "endX": u,
                    "endY": -v,
                },
            )
        )
    edit(doc)
    path = tmp_path / "fixture.eprj3"
    profile = {
        "boards": {"b": {"uuid": "b", "title": "Test"}},
        "pcbs": {"pcb": {"uuid": "pcb", "board": "b"}},
    }
    path.write_text(compact({"profile": profile}))
    (tmp_path / "board.epcb2").write_text(
        "".join(compact(h) + "||" + compact(r) + "|\n" for h, r in doc)
    )
    return Project.read(path)


def test_preflight_does_not_infer_fill_or_change_input(tmp_path):
    p = project(tmp_path)
    before = p.streams["board.epcb2"].documents()
    result = preflight_geometry(p)
    assert result["project_sha256"] == p.digest
    assert result["board"] == "b" and result["pcb"] == "pcb"
    assert result["evidence"] == "plan" and result["layers"] == [1, 15, 16, 2]
    assert result["pours"] == 1 and result["trace_segments"] == 3
    assert result["shorts"] == [] and result["disconnected_nets"] == ["GND"]
    assert result["open_ends"] == 6
    assert preflight_geometry(p) == json.loads(compact(result))
    assert (
        p.streams["board.epcb2"].documents() == before
        and inventory(tmp_path) == p.files
    )


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda d: d[-1][1].update(layerId=1), "[Ss]hort.*first.*cross"),
        (lambda d: d[-1][1].update(endX=498), "outside.*cross"),
        (lambda d: d[-1][1].update(netName="unknown"), "net"),
        (lambda d: d[-1][1].update(width=0), "trace"),
        (lambda d: d[-1][1].pop("startX"), "startX"),
        (lambda d: d[-1][0].update(type="ARC"), "arc"),
        (lambda d: d[-1][0].update(type="FILL"), "copper"),
        (lambda d: d[-4][1].update(path=[]), "pour"),
        (lambda d: d[-4][1].update(path=[[10, 0, "L", 40, 0, 40, -30]]), "pour"),
        (
            lambda d: d[-4][1].update(pourType={"pourType": "SOLID", "fineness": 0}),
            "pour",
        ),
        (lambda d: d.pop(-4), "pour"),
    ],
)
def test_refuses_unverifiable_candidate(tmp_path, edit, message):
    p = project(tmp_path, edit)
    with pytest.raises(ValueError, match=message):
        preflight_geometry(p)
    assert inventory(tmp_path) == p.files


def test_short_across_a_plated_hole(tmp_path):
    def add_via(doc):
        doc.append(
            (
                {"type": "VIA", "id": "through"},
                {
                    "centerX": 200,
                    "centerY": -100,
                    "viaDiameter": 30,
                    "holeDiameter": 12,
                    "viaType": "NORMAL",
                    "netName": "VCC",
                },
            )
        )

    with pytest.raises(ValueError, match="[Ss]hort.*through"):
        preflight_geometry(project(tmp_path, add_via))


def test_stale_digest_fails_before_geometry(tmp_path):
    p = project(tmp_path)
    path = tmp_path / "board.epcb2"
    path.write_text(path.read_text().replace('"width":8', '"width":9'))
    with pytest.raises(ValueError, match="Stale"):
        preflight_geometry(p)


def test_route_over_cutout_is_not_silently_clipped(tmp_path):
    def cut(doc):
        doc.append(
            (
                {"type": "FILL", "id": "cutout"},
                {"layerId": 12, "path": [["CIRCLE", 180, -100, 10]]},
            )
        )

    with pytest.raises(ValueError, match="outside.*first"):
        preflight_geometry(project(tmp_path, cut))


def test_cached_fills_cannot_replace_unfilled_plan(tmp_path):
    def old(doc):
        doc.append(
            (
                {"type": "POURED", "id": compact(["POURED", "plane"])},
                {
                    "pourFill": [
                        {
                            "fill": True,
                            "path": [["R", 0, 0, 500, 500, 0, 0]],
                            "strokeWidth": 0,
                        }
                    ]
                },
            )
        )

    result = preflight_geometry(project(tmp_path, old))
    assert result["evidence"] == "plan" and result["disconnected_nets"] == ["GND"]


@pytest.mark.parametrize(
    "paths",
    [
        [["R", 750, -50, 100, 100, 0, 0]],
        [["R", 40, -50, 100, 100, 0, 0]] * 2,
    ],
)
def test_no_pour_area_on_board(tmp_path, paths):
    with pytest.raises(ValueError, match="pour"):
        preflight_geometry(project(tmp_path, lambda doc: doc[-4][1].update(path=paths)))
