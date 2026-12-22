"""Batch edits use saved EPRJ3 records, including repeated footprint instances."""

import pytest
from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import compact

pytest.importorskip("shapely")

from easyeda_powertoys.candidate import changes
from easyeda_powertoys.design import MIL, Design, records
from easyeda_powertoys.land_edit import LandEdit, edit_lands


@pytest.fixture
def saved(tmp_path):
    def row(kind, ident, **body):
        return compact({"type": kind, "id": ident}) + "||" + compact(body) + "|\n"

    root = tmp_path / "seed"
    (root / "pcb").mkdir(parents=True)
    manifest = root / "seed.eprj3"
    manifest.write_text(
        compact(
            {
                "profile": {
                    "boards": {"b": {"uuid": "b", "title": "Demo"}},
                    "pcbs": {"pcb": {"board": "b", "uuid": "pcb"}},
                }
            }
        )
    )
    text = row("DOCHEAD", "head", docType="FOOTPRINT", uuid="fp", version="v1")
    text += row("META", "META", title="header")
    for i in (1, 2):
        text += row(
            "PAD",
            f"p{i}",
            num=str(i),
            layerId=12,
            centerX=i * 100,
            centerY=0,
            padAngle=0,
            relativeAngle=0,
            padOffsetX=0,
            padOffsetY=0,
            locked=i == 2,
            plated=True,
            specialPad=[],
            defaultPad={"padType": "RECT", "width": 40, "height": 50},
            hole={"holeType": "ROUND", "width": 20, "height": 20},
            topSolderExpansion=1,
            bottomSolderExpansion=1,
            connectMode=None,
            spokeAngle=None,
            spokeSpace=None,
            spokeWidth=None,
            future={"keep": 1},
        )
    text += row("DOCHEAD", "head", docType="PCB", uuid="pcb")
    for ref in ("J1", "J2"):
        text += row(
            "COMPONENT",
            ref,
            layerId=1,
            x=0,
            y=0,
            angle=90 if ref == "J2" else 0,
            locked=False,
        )
        for key, value in [("Designator", ref), ("Footprint", "fp")]:
            text += row("ATTR", ref + key, parentId=ref, key=key, value=value)
        for i in (1, 2):
            text += row(
                "PAD_NET", compact(["PAD_NET", ref, str(i), f"p{i}"]), padNet="GND"
            )
    text += row("POUR", "zone", layerId=1) + row("POURED", "fill", parentId="zone")
    (root / "pcb" / "board.epcb2").write_text(text)
    project = Project.read(manifest)
    return project, Design(project.streams["pcb/board.epcb2"].documents())


USERS = ("J1", "J2")
RESIZE = LandEdit(USERS, "1", size=(1.2, 1.8), thermal=(0.25, 0.35))


def test_geometry_and_thermal_follow_shared_definition(saved):
    project, board = saved
    target = edit_lands(project, board, [RESIZE], expected_digest=project.digest)
    assert changes(board, target)["footprints"] == list(USERS)
    assert target.needs_repour and not records(target.doc, "POURED")
    assert not board.needs_repour and records(board.doc, "POURED")
    for ref, size in zip(USERS, [(1.2, 1.8), (1.8, 1.2)], strict=True):
        before, after = board.pad(ref, "1"), target.pad(ref, "1")
        assert before.center == after.center and before.hole.equals(after.hole)
        assert before.net == after.net == "GND"
        for layer in (1, 2):
            x, y, u, v = after.land(layer).bounds
            assert (u - x, v - y) == pytest.approx(size)
            assert after.opening_on(layer).bounds[0] == pytest.approx(x - 0.0254)
    pad, other = records(target.docs["fp"], "PAD")
    original, untouched = records(board.docs["fp"], "PAD")
    assert other == untouched
    assert pad[1] == dict(
        original[1],
        defaultPad={"padType": "RECT", "width": 1.2 / MIL, "height": 1.8 / MIL},
        connectMode="DIVERGENCE",
        spokeSpace=0.25 / MIL,
        spokeWidth=0.35 / MIL,
    )
    assert Project.read(project.manifest).digest == project.digest
    retry = edit_lands(project, target, [RESIZE], expected_digest=project.digest)
    assert retry.docs == target.docs


def test_noop_keeps_poured_data(saved):
    project, board = saved
    same = LandEdit(USERS, "1", size=(1.016, 1.27))
    target = edit_lands(project, board, [same], expected_digest=project.digest)
    assert compact(target.docs) == compact(board.docs)
    assert not target.needs_repour


@pytest.mark.parametrize(
    "requests",
    [
        [LandEdit(("J1",), "1", size=(1, 1))],
        [LandEdit(USERS, "1", size=(0.3, 0.3))],
        [LandEdit(USERS, "1", size=(True, 1))],
        [LandEdit(USERS, "1", thermal=(0.25, float("nan")))],
        [LandEdit(USERS, "1", thermal=(0, 0.35))],
        [LandEdit(USERS, "1")],
        [RESIZE, RESIZE],
        [RESIZE, LandEdit(USERS, "2", size=(1, 1))],
    ],
)
def test_refusal_is_atomic(saved, requests):
    project, board = saved
    before = compact(board.docs)
    with pytest.raises(ValueError):
        edit_lands(project, board, requests, expected_digest=project.digest)
    assert compact(board.docs) == before and not board.needs_repour


def test_source_and_candidate_binding(saved):
    project, board = saved
    with pytest.raises(ValueError):
        edit_lands(project, board, [RESIZE], expected_digest="later")
    wrong = board.fork()
    wrong.doc[0][1]["uuid"] = "other"
    with pytest.raises(ValueError):
        edit_lands(project, wrong, [RESIZE], expected_digest=project.digest)
    wrong = board.fork()
    records(wrong.docs["fp"], "PAD")[1][1]["future"]["keep"] = 2
    with pytest.raises(ValueError):
        edit_lands(project, wrong, [RESIZE], expected_digest=project.digest)
    project.manifest.write_text(project.manifest.read_text() + "\n")
    with pytest.raises(ValueError):
        edit_lands(project, board, [RESIZE], expected_digest=project.digest)


def test_serialized_copper_and_controls_survive_reparse(saved):
    from easyeda_powertoys.eprj3 import Stream
    from easyeda_powertoys.transaction import patch

    project, board = saved
    target = edit_lands(project, board, [RESIZE], expected_digest=project.digest)
    raw = patch(project.streams["pcb/board.epcb2"], target.docs)
    reopened = Design(Stream.parse(raw).documents())
    assert compact(reopened.docs) == compact(target.docs)
    assert reopened.pad("J2", "1").land(2).area == pytest.approx(1.2 * 1.8)
    assert not records(reopened.doc, "POURED")


@pytest.mark.parametrize("angle", ["absent", 45])
def test_thermal_preserves_existing_angle_or_absence(saved, angle):
    project, board = saved
    path = project.manifest.parent / "pcb/board.epcb2"
    replacement = "" if angle == "absent" else '"spokeAngle":45,'
    path.write_text(path.read_text().replace('"spokeAngle":null,', replacement))
    project = Project.read(project.manifest)
    board = Design(project.streams["pcb/board.epcb2"].documents())
    request = LandEdit(USERS, "1", thermal=(0.25, 0.35))
    target = edit_lands(project, board, [request], expected_digest=project.digest)
    pad = records(target.docs["fp"], "PAD")[0][1]
    assert pad.get("spokeAngle", "absent") == angle
    assert pad["defaultPad"] == records(board.docs["fp"], "PAD")[0][1]["defaultPad"]


def test_unknown_thermal_schema_rejected(saved):
    project, _ = saved
    path = project.manifest.parent / "pcb/board.epcb2"
    path.write_text(path.read_text().replace('"spokeWidth":null,', ""))
    project = Project.read(project.manifest)
    board = Design(project.streams["pcb/board.epcb2"].documents())
    with pytest.raises(ValueError):
        edit_lands(project, board, [RESIZE], expected_digest=project.digest)
