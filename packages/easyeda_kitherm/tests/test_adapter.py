"""Exercise complete synthetic EPRJ3 streams and the actual KiTherm reader."""

import hashlib
import json
import subprocess
import sys
from importlib.util import find_spec
from math import pi
from pathlib import Path

import pytest
from easyeda_kitherm import export_project, load_board
from easyeda_kitherm._vendor.kitherm import kicad as K
from easyeda_kitherm._vendor.kitherm import project as P
from easyeda_kitherm._vendor.kitherm.mask import openings
from easyeda_kitherm.adapter import _zone_points
from easyeda_powertoys.copper import CopperBoard
from easyeda_powertoys.eprj3 import Project, inventory
from easyeda_powertoys.native import seal
from shapely import Point, Polygon

MIL = 0.0254
SETTINGS = {"power": {"R1": 0.25}, "ambient_c": 22, "h": 8}


def sample(root, *, inner=False, fill=True, dnp=False, drill=False):
    root.mkdir()
    path = root / "demo.eprj3"
    path.write_text(
        json.dumps(
            {
                "profile": {
                    "boards": {"b": {"uuid": "b", "title": "Sample"}},
                    "pcbs": {"p": {"uuid": "p", "board": "b"}},
                }
            }
        )
    )
    rows = []

    def add(kind, key=None, /, **data):
        head = {"type": kind}
        if key is not None:
            head["id"] = json.dumps(key) if isinstance(key, list) else key
        rows.append(json.dumps(head) + "||" + json.dumps(data) + "|")

    add("DOCHEAD", docType="FOOTPRINT", uuid="f")
    for i in ("1", "2"):
        add(
            "PAD",
            "pin" + i,
            num=i,
            layerId=12 if drill else 1,
            centerX=-50 if i == "1" else 50,
            centerY=10,
            padAngle=0,
            plated=drill,
            specialPad=[],
            padOffsetX=0,
            padOffsetY=0,
            relativeAngle=0,
            defaultPad={"padType": "RECT", "width": 40, "height": 60},
            hole={
                "holeType": "ROUND",
                "width": 12 if drill else 0,
                "height": 12 if drill else 0,
            },
            topSolderExpansion=2,
            bottomSolderExpansion=1,
        )
    add("DOCHEAD", docType="PCB", uuid="p")
    layers = [(1, "TOP"), (361, "SUBSTRATE")]
    if inner:
        layers.extend(
            [(16, "SIGNAL"), (362, "SUBSTRATE"), (15, "SIGNAL"), (363, "SUBSTRATE")]
        )
    layers.append((2, "BOTTOM"))
    for z, (n, kind) in enumerate(layers):
        add("LAYER", ["LAYER", n], layerType=kind, use=kind != "SUBSTRATE")
        add(
            "LAYER_PHYS",
            ["LAYER_PHYS", n],
            zIndex=z,
            thickness=20 if kind == "SUBSTRATE" else 1,
        )
    add("POLY", "outer", layerId=11, path=["R", 0, 0, 600, 400, 0, 0])
    add("FILL", "cut", layerId=12, path=[["CIRCLE", 525, -320, 20]])
    for ref, x, side in [("R1", 150, 1), ("R2", 450, 2)]:
        add(
            "COMPONENT",
            ref,
            layerId=side,
            x=x,
            y=-200,
            angle=0 if side == 1 else 90,
            locked=False,
        )
        for k, v in [
            ("Designator", ref),
            ("Footprint", "f"),
            ("Value", "1k"),
            ("DNP", "yes" if dnp else "no"),
        ]:
            add("ATTR", ref + k, parentId=ref, key=k, value=v)
        for i in ("1", "2"):
            add(
                "PAD_NET",
                ["PAD_NET", ref, i, "pin" + i],
                padNet="GND" if i == "1" else "VIN",
            )
    add(
        "LINE",
        "line",
        startX=100,
        startY=-190,
        endX=100,
        endY=-100,
        width=12,
        layerId=1,
        netName="GND",
    )
    add(
        "VIA",
        "via",
        viaType="NORMAL",
        centerX=100,
        centerY=-100,
        viaDiameter=28,
        holeDiameter=12,
        netName="GND",
    )
    add(
        "POUR",
        "ground",
        netName="GND",
        layerId=16 if inner else 2,
        pourType={"pourType": "SOLID", "fineness": 1},
    )
    if fill:
        add(
            "POURED",
            ["POURED", "ground"],
            pourFill=[
                {
                    "fill": True,
                    "strokeWidth": 0,
                    "path": [["R", 3, -3, 32, 30, 0, 0], ["R", 24, -12, 6, 10, 0, 0]],
                }
            ],
        )
    (root / "sample.epcb2").write_text("\n".join(rows) + "\n")
    return path


def test_native_objects_and_portable_project(tmp_path):
    path = sample(tmp_path / "source", inner=True)
    before = inventory(path.parent)
    board = load_board(path, board="b")
    assert isinstance(board, K.Board)
    assert board.size == pytest.approx((600 * MIL, 400 * MIL))
    assert board.copper_layers() == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert board.thickness == pytest.approx(64 * MIL)
    assert len(board.outline) == 2
    fp = board.footprint("R2")
    assert fp.side == "bottom"
    p = fp.pads[0]
    assert (p.x, p.y) == pytest.approx((460 * MIL, 250 * MIL))
    assert (p.lx, p.ly) == pytest.approx((-50 * MIL, 10 * MIL))
    assert p.layers == ["B.Cu"] and p.net == "GND"
    assert board.vias[0].drill == pytest.approx(12 * MIL)
    assert board.tracks[0][2:] == pytest.approx(
        [v * MIL for v in (100, 190, 100, 100, 12)]
    )
    (zone,) = board.zones
    assert zone.layer == "In1.Cu"
    shell, holes = K.unfracture(zone.pts)
    assert len(holes) == 1 and not Polygon(shell, holes).contains(
        Polygon(holes[0]).centroid
    )
    out = tmp_path / "results"
    config = export_project(path, out, **SETTINGS)
    assert inventory(path.parent) == before
    report = json.loads((out / "conversion.json").read_text())
    assert report["kitherm"] == "0.4.0"
    assert report["kitherm_commit"] == "703e35d70eb451b2c277362a7f7b1965debdd50a"
    assert "solver" not in report and not (out / "thermal_sim").exists()
    assert report["mask_openings"] == 4 and report["copper"] == "saved"
    assert report["pcb_uuid"] == "p" and report["native_check_sha256"] is None
    assert report["files"] == {
        f.name: hashlib.sha256(f.read_bytes()).hexdigest()
        for f in (config, out / "board.kicad_pcb")
    }
    assert "stale" in " ".join(report["warnings"])
    moved = out.rename(tmp_path / "moved")
    settings = P.load(moved / config.name)
    assert settings["geometry"]["copper_source"] == "builtin"
    assert settings["sources"][0]["power"] == 0.25
    assert settings["ambient_C"] == 22 and settings["boundaries"][0]["h"] == 8
    assert P.validate(settings) == []
    assert P.load_board(settings).zones == board.zones
    mask = openings(P.board_path(settings))
    assert len(mask["F"]) == len(mask["B"]) == 2
    assert Polygon(mask["B"][0]).area == pytest.approx(
        (40 * 60 + 2 * 100 * 2 + pi * 2**2) * MIL**2, abs=2e-6
    )


def test_through_hole(tmp_path):
    path = sample(tmp_path / "source", drill=True)
    cfg = export_project(path, tmp_path / "result", **SETTINGS)
    pad = P.load_board(P.load(cfg)).footprint("R1").pads[0]
    assert pad.type == "thru_hole" and pad.layers == ["F.Cu", "B.Cu"]
    assert pad.drill == pytest.approx(12 * MIL)
    assert len(P.load_board(P.load(cfg)).outline) == 2


def test_footprint_mounting_holes_cut_the_dielectric(tmp_path):
    path = sample(tmp_path / "source", drill=True)
    pcb = path.parent / "sample.epcb2"
    lines = pcb.read_text().splitlines()
    head, raw = lines[2].removesuffix("|").split("||")
    pin = json.loads(raw)
    pin.update(
        plated=False,
        defaultPad={"padType": "ELLIPSE", "width": 12, "height": 12},
    )
    lines[2] = head + "||" + json.dumps(pin) + "|"
    pcb.write_text("\n".join(lines) + "\n")
    cfg = export_project(path, tmp_path / "out", **SETTINGS)
    project = P.load(cfg)
    board = P.load_board(project)
    dielectric = Polygon(board.outline[0], board.outline[1:])
    assert len(dielectric.interiors) == 3
    for fp in board.footprints:
        land, hole = fp.pads
        assert hole.type == "np_thru_hole"
        assert not dielectric.covers(Point(hole.x, hole.y))
        assert dielectric.covers(Point(land.x, land.y))
    assert project["sources"][0]["body"]["w"] == pytest.approx(40 * MIL)


def test_unplated_copper_rings_are_not_silently_filled(tmp_path):
    path = sample(tmp_path / "source", drill=True)
    pcb = path.parent / "sample.epcb2"
    pcb.write_text(pcb.read_text().replace('"plated": true', '"plated": false'))
    with pytest.raises(ValueError, match="unplated"):
        load_board(path)


def test_rotated_custom_copper_on_both_sides(tmp_path):
    path = sample(tmp_path / "source")
    pcb = path.parent / "sample.epcb2"
    pcb.write_text(
        pcb.read_text()
        .replace('"padAngle": 0', '"padAngle": 32')
        .replace('"width": 40, "height": 60', '"width": 40, "height": 60, "radius": 4')
    )
    physical = CopperBoard.from_project(Project.read(path))
    cfg = export_project(
        path, tmp_path / "out", **(SETTINGS | {"power": {"R1": 0.25, "R2": 0.1}})
    )
    project = P.load(cfg)
    board = P.load_board(project)
    assert [s["power"] for s in project["sources"]] == [0.25, 0.1]
    for pad in physical.pads:
        loaded = next(p for p in board.footprint(pad.ref).pads if p.number == pad.pin)
        (loop,) = K.pad_polygons(loaded)
        assert (Polygon(loop) ^ pad.copper).area < 1e-10


def test_reject_heat_source_on_wrong_side(tmp_path):
    path = sample(tmp_path / "source")
    pcb = path.parent / "sample.epcb2"
    pcb.write_text(
        pcb.read_text().replace('"layerId": 1, "centerX"', '"layerId": 2, "centerX"')
    )
    with pytest.raises(ValueError, match="mounting-side"):
        export_project(path, tmp_path / "out", **SETTINGS)


def test_reject_ambiguous_solver_groups(tmp_path):
    path = sample(tmp_path / "source")
    pcb = path.parent / "sample.epcb2"
    pcb.write_text(pcb.read_text().replace("R1", "R-1").replace("R2", "R_1"))
    with pytest.raises(ValueError, match="group"):
        export_project(
            path, tmp_path / "out", **(SETTINGS | {"power": {"R-1": 0.1, "R_1": 0.2}})
        )


@pytest.mark.parametrize(
    "kwargs,reason",
    [
        ({"power": {"X": 1}}, "Unknown"),
        ({"power": {"R1": float("nan")}}, "Power"),
        ({"power": {}}, "at least one"),
        ({"h": 0}, "Convection"),
        ({"ambient_c": -300}, "ambient"),
    ],
)
def test_rejected_settings(tmp_path, kwargs, reason):
    path = sample(tmp_path / "source")
    with pytest.raises(ValueError, match=reason):
        export_project(path, tmp_path / "output", **(SETTINGS | kwargs))
    assert list(tmp_path.iterdir()) == [path.parent]


def test_reject_missing_copper_and_dnp(tmp_path):
    path = sample(tmp_path / "missing", fill=False)
    with pytest.raises(ValueError, match="cover each zone"):
        load_board(path)
    path = sample(tmp_path / "omitted", dnp=True)
    assert len(load_board(path).footprints) == 2
    with pytest.raises(ValueError, match="DNP"):
        export_project(path, tmp_path / "out", **SETTINGS)
    pcb = path.parent / "sample.epcb2"
    pcb.write_text(pcb.read_text().replace('"yes"', '"unknown"'))
    with pytest.raises(ValueError, match="DNP flag"):
        load_board(path)


def test_reject_overwrite_and_inside_project(tmp_path):
    path = sample(tmp_path / "source")
    link = tmp_path / "alias"
    link.symlink_to(path.parent, target_is_directory=True)
    folders = [link, path.parent]
    if (tmp_path / "SOURCE").exists():
        folders.append(tmp_path / "SOURCE")
    for folder in folders:
        with pytest.raises(ValueError, match="outside"):
            export_project(path, folder / "inside", **SETTINGS)
    with pytest.raises(FileExistsError):
        export_project(path, tmp_path, **SETTINGS)


def test_only_roundoff_may_be_removed_from_a_pour():
    hole = [(1, 1), (1, 2), (2, 2), (2, 1)]

    def island(delta):
        return Polygon([(0, 0), (3, 0), (3 + delta, delta), (3, 3), (0, 3)], [hole])

    recovered = Polygon(*K.unfracture(_zone_points(island(2.84e-14))))
    assert recovered.equals(island(0)) and len(recovered.interiors) == 1
    with pytest.raises(ValueError, match="copper"):
        _zone_points(island(1e-8))


def test_solver_failure_leaves_no_export(tmp_path, monkeypatch):
    path = sample(tmp_path / "source")
    out = tmp_path / "result"
    before = inventory(path.parent)
    monkeypatch.setattr("easyeda_kitherm.solver.find_spec", lambda name: None)
    with pytest.raises(RuntimeError, match=r"easyeda-kitherm\[solver\]"):
        export_project(path, out, solve="mesh", **SETTINGS)
    with pytest.raises(ValueError, match="solve"):
        export_project(path, out, solve="other", **SETTINGS)
    assert list(tmp_path.iterdir()) == [path.parent]
    assert inventory(path.parent) == before


def _cli_args(tmp_path):
    path = sample(tmp_path / "source")
    args = [
        Path(sys.executable).with_name("easyeda-kitherm"),
        path,
        "--out",
        tmp_path / "result",
        "--power",
        "R1=0.25",
        "--ambient-c",
        "22",
        "--h",
        "8",
    ]
    return args


def test_cli(tmp_path):
    args = _cli_args(tmp_path)
    first = subprocess.run(args, capture_output=True, text=True, check=True)
    assert Path(json.loads(first.stdout)["project"]).exists()
    assert not first.stderr
    retry = subprocess.run(args, capture_output=True, text=True, check=False)
    assert retry.returncode == 1 and not retry.stdout and "exists" in retry.stderr
    duplicate = subprocess.run(
        [*args, "--power", "R1=0.2"], capture_output=True, text=True, check=False
    )
    assert duplicate.returncode == 2


def test_mesh_install(tmp_path):
    args = _cli_args(tmp_path)
    before = inventory(args[1].parent)
    proc = subprocess.run(
        [*args, "--solve", "mesh"], check=False, capture_output=True, text=True
    )
    assert inventory(args[1].parent) == before
    if find_spec("gmsh") is None or find_spec("scipy") is None:
        assert proc.returncode == 1 and not proc.stdout
        assert "easyeda-kitherm[solver]" in proc.stderr
        assert list(tmp_path.iterdir()) == [args[1].parent]
        return
    assert proc.returncode == 0, proc.stderr
    paths = json.loads(proc.stdout)
    report = json.loads(Path(paths["report"]).read_text())
    result = Path(paths["results"])
    assert report["solver"]["method"] == "mesh"
    assert result == tmp_path / "result" / report["solver"]["results"]
    for name, digest in report["files"].items():
        assert (
            hashlib.sha256((tmp_path / "result" / name).read_bytes()).hexdigest()
            == digest
        )
    moved = (tmp_path / "result").rename(tmp_path / "moved")
    result = moved / report["solver"]["results"]
    data = json.loads(result.read_text())
    assert (result.parent / data["vtu"]).is_file()
    assert data["power_in_W"] == pytest.approx(0.25)
    assert data["heat_out_W"] == pytest.approx(0.25, rel=1e-3)
    assert data["T_max_C"] > 22 and not data["problems"]
    for path in moved.rglob("*.json"):
        assert str(tmp_path.resolve()) not in path.read_text()


def test_slot_requires_consent(tmp_path):
    path = sample(tmp_path / "source", drill=True)
    pcb = path.parent / "sample.epcb2"
    pcb.write_text(
        pcb.read_text().replace(
            '"holeType": "ROUND", "width": 12', '"holeType": "SLOT", "width": 18'
        )
    )
    with pytest.raises(ValueError, match="slot"):
        load_board(path)
    model = load_board(path, approximate_slots=True)
    assert len([w for w in model.warnings if "plated slot" in w]) == 4
    assert model.footprint("R1").pads[0].drill == pytest.approx(12 * MIL)
    with pytest.raises(ValueError, match="boolean"):
        load_board(path, approximate_slots="false")


def test_missing_stack_and_invalid_evidence(tmp_path):
    path = sample(tmp_path / "source")
    bad = tmp_path / "check.json"
    bad.write_text("{}")
    with pytest.raises(ValueError, match="native-check"):
        load_board(path, check=bad)
    project = Project.read(path)
    proof = seal(
        {
            "schema": "native-check/2",
            "files": project.files,
            "summary": {"status": "failed"},
            "report": {
                "board": "Sample",
                "pcb": "p",
                "project_sha256": project.digest,
                "sheets": {},
            },
        }
    )
    bad.write_text(json.dumps(proof))
    with pytest.raises(ValueError, match="Native check failed"):
        load_board(path, check=bad)
    (path.parent / "other.txt").write_text("changed")
    with pytest.raises(ValueError, match="does not match"):
        load_board(path, check=bad)
    pcb = path.parent / "sample.epcb2"
    pcb.write_text(
        "\n".join(
            row for row in pcb.read_text().splitlines() if "LAYER_PHYS" not in row
        )
    )
    with pytest.raises(ValueError, match="stack|layer|Layer|copper"):
        load_board(path)


def test_failed_snapshot_is_never_published(tmp_path):
    path = sample(tmp_path / "source")
    pcb = path.parent / "sample.epcb2"
    pcb.write_text(pcb.read_text().replace("1k", r"a\"b"))
    before = inventory(path.parent)
    with pytest.raises(ValueError, match="identifier"):
        export_project(path, tmp_path / "output", **SETTINGS)
    assert list(tmp_path.iterdir()) == [path.parent]
    assert before == inventory(path.parent)
