"""Small reproducible physical inputs and solver-independent failure checks."""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import shapely as sh
from easyeda_openems.adapter import prepare
from easyeda_openems.artifacts import load, manifest, seal, stage, verify
from easyeda_openems.compare import compare
from easyeda_openems.coupon import coupon
from easyeda_openems.geometry import model, parts
from easyeda_openems.results import metrics, report, scatter, touchstone
from easyeda_openems.solver import run
from easyeda_powertoys import Project
from easyeda_powertoys.copper import CopperBoard
from easyeda_powertoys.eprj3 import inventory
from easyeda_powertoys.measurements import metal


def saved(tmp_path, pair=False):
    folder = tmp_path / "fixture"
    coupon(folder, pair)
    path = folder / "source/line.eprj3"
    return path, folder / "settings.json"


@pytest.fixture
def case(tmp_path):
    path, config = saved(tmp_path)
    prepare(path, "b", config, tmp_path / "case")
    return verify(tmp_path / "case/case.json", "case")


def test_physical_case(tmp_path, monkeypatch):
    path, cfg = saved(tmp_path)
    files = inventory(path.parent)
    reads = []
    original = Project.read

    def wrapped(p):
        reads.append(p)
        return original(p)

    monkeypatch.setattr(Project, "read", wrapped)
    case = prepare(path, "b", cfg, tmp_path / "case")
    assert reads == [path]
    b = CopperBoard.from_project(original(path))
    assert inventory(path.parent) == files
    assert case["copper"] == "saved"
    g = case["geometry"]
    assert g["layer_ids"] == (1, 2) and g["dielectric_mm"] == (1.0,)
    for m in g["metal"]:
        poly = sh.geometry.shape(m["shape"])
        assert poly.area == pytest.approx(132 if m["layer"] == 1 else 1200)
        assert poly.symmetric_difference(metal(b, m["net"], m["layer"])).area < 1e-7
    assert model(case)["cells"] == 176418
    for dest in (path.parent / "out", tmp_path / "case"):
        with pytest.raises(ValueError):
            prepare(path, "b", cfg, dest)
    with pytest.raises(ValueError):
        prepare(path, "other", cfg, tmp_path / "other")
    with pytest.raises(ValueError):
        prepare(path, "b", cfg, tmp_path / "bad", cfg)


def test_slots_and_voids(case):
    g = case["geometry"]
    for i, (x, plated) in enumerate([(10, True), (35, False)]):
        slot = sh.LineString([(x, 4), (x + 2, 4)]).buffer(0.25)
        g["holes"].append(
            {
                "net": "GND",
                "shape": sh.geometry.mapping(slot),
                "plated": plated,
                "id": str(i),
            }
        )
    m = model(case, True)
    assert [s["kind"] for s in m["solids"]].count("wall") == 1
    assert [s["kind"] for s in m["solids"]].count("air") == 2
    outer = sh.box(1, 2, 45, 19).difference(slot).difference(sh.Point(9, 3).buffer(0.3))
    rebuilt = sh.union_all([sh.Polygon(coords) for coords in parts(outer)])
    assert outer.symmetric_difference(rebuilt).area < 1e-10


@pytest.mark.parametrize(
    "setting,key,value",
    [
        ("mesh", "max_cells", 10),
        ("mesh", "max_bytes", 100),
        ("mesh", "max_growth", 0.5),
        ("mesh", "boundaries", ["MUR"] * 6),
        ("analysis", "frequencies_hz", [2, 1]),
        ("analysis", "reference_ohm", 0),
        ("materials", "copper", "unspecified"),
        ("materials", "dielectric_S_m", [-1]),
        ("analysis", "end_ratio", 1),
    ],
)
def test_limits(case, setting, key, value):
    case["settings"][setting][key] = value
    with pytest.raises(ValueError):
        model(case)


@pytest.mark.parametrize(
    "key,value",
    [
        ("net", "missing"),
        ("side", "right"),
        ("width_mm", 3),
        ("feed_mm", 1),
        ("plane_mm", 10),
        ("reference_ohm", 75),
    ],
)
def test_contacts(case, key, value):
    case["settings"]["ports"][0][key] = value
    with pytest.raises((ValueError, KeyError)):
        model(case)


def test_four_port(tmp_path):
    p, c = saved(tmp_path, True)
    case = prepare(p, "b", c, tmp_path / "c")
    assert len(model(case)["ports"]) == 4
    case["settings"]["ports"].reverse()
    with pytest.raises(ValueError, match="order"):
        model(case)
    s = np.zeros((4, 4, 2), complex)
    s[2, 0] = s[3, 1] = 1j
    data = metrics(s, "pair", 50)
    np.testing.assert_allclose(data["Sdd21"], [[0, 1]] * 2)
    np.testing.assert_allclose(data["Scd21"], 0, atol=1e-15)
    s[3, 1] = 0
    assert metrics(s, "pair", 50)["Scd21"][0][1] == pytest.approx(0.5)
    assert metrics(s, "coupled", 50)["FEXT"] == data["S41"]
    touchstone(tmp_path / "line.s4p", s, [1, 2], 50)
    rows = (tmp_path / "line.s4p").read_text().splitlines()
    assert len(rows) == 9 and rows[3].split()[:2] == ["0.0", "1.0"]


def test_normalization_and_port_order(tmp_path):
    a = np.array([[1.0, 0.07], [0.05, 1.0]])
    s = np.array([[0.01, 0.3j], [-0.2j, 0.07]])
    b = s @ a
    result = scatter([(a[:, i, None], b[:, i, None]) for i in range(2)])
    np.testing.assert_allclose(result[:, :, 0], s, atol=1e-14)
    file = tmp_path / "test.s2p"
    touchstone(file, s[:, :, None], [1e9], 50)
    np.testing.assert_allclose(
        np.loadtxt(file, skiprows=1),
        [1e9, 0.01, 0, 0, -0.2, 0, 0.3, 0.07, 0],
        atol=1e-14,
    )
    with pytest.raises(ValueError):
        touchstone(file, s[:1, :, None], [1e9], 50)


def test_corruption(case, tmp_path):
    f = tmp_path / "case/case.json"
    case["board"] = "different"
    f.write_text(json.dumps(case))
    with pytest.raises(ValueError, match="digest"):
        run(f, Path(sys.executable), tmp_path / "out")
    with pytest.raises(ValueError, match="interpreter"):
        f2 = tmp_path / "original"
        del case["sha256"], case["schema"]
        seal(f2, "case", **case)
        run(f2, tmp_path / "absent", tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_timeout_and_retry(case, tmp_path):
    import os

    if os.name != "posix":
        pytest.skip("POSIX process group test")
    prog = tmp_path / "delay"
    prog.write_text("#!/bin/sh\nsleep 10\n")
    prog.chmod(0o700)
    for error in (subprocess.TimeoutExpired, ValueError):
        with pytest.raises(error):
            run(tmp_path / "case/case.json", prog, tmp_path / "results", 0.5)
        assert not (tmp_path / "results").exists()
        prog.write_text("#!/bin/sh\nexit 3\n")
    assert len(list(tmp_path.glob("ems-failed-*/failure.txt"))) == 2


def test_no_partial_runs(tmp_path):
    root = tmp_path / "run"
    root.mkdir()
    (root / "probe").write_text("ok")
    seal(root / "run.json", "run", files=manifest(root, "run.json"))
    (root / "probe").unlink()
    with pytest.raises(ValueError, match="changed"):
        report(root, tmp_path / "output")
    with pytest.raises(KeyboardInterrupt), stage(tmp_path / "retry"):
        raise KeyboardInterrupt
    assert not (tmp_path / "retry").exists()


def test_comparison(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    rule = tmp_path / "rule"
    common = {
        "stack_sha256": "stack",
        "grid_sha256": "base",
        "versions": {},
        "status": "screened",
        "failures": [],
        "ports": [],
        "assumptions": [],
        "settings": {
            "mesh": {"max_step_mm": [1] * 3, "air_mm": [1] * 6},
            "materials": {"epsilon_r": [3.66]},
        },
        "source_sha256": "source",
        "geometry_sha256": "line",
        "board": "b",
        "pcb": "p",
        "receipt": None,
        "normalization": "waves",
        "copper": "saved",
        "window_delta": 0.01,
        "frequencies_hz": [1, 2],
        "reference_ohm": 50,
        "mixed_ohm": None,
    }
    one = seal(a, "report", metrics={"S11": [[0.1, 0], [0.2, 0]]}, **common)
    two = seal(
        b,
        "report",
        metrics={"S11": [[0.3, 0], [0.4, 0]]},
        **{**common, "geometry_sha256": "stub"},
    )
    policy = {
        "change": "width",
        "metric": "S11",
        "goal": "minimize",
        "mesh_tolerance": 0.03,
    }
    rule.write_text(json.dumps(policy))
    for i, target in enumerate([a, b]):
        res = compare(
            a, target, rule, tmp_path.parent / (tmp_path.name + "-diff" + str(i))
        )
        assert res["decision"] == "inconclusive"
    from copy import deepcopy

    def study_files(r, prefix):
        files = []
        for i in range(4):
            cfg = deepcopy(common)
            cfg["geometry_sha256"] = r["geometry_sha256"]
            if i < 3:
                cfg["grid_sha256"] = str(i)
            if i < 2:
                cfg["settings"]["mesh"]["max_step_mm"] = [0.5 / (1 + i)] * 3
            elif i == 2:
                cfg["settings"]["mesh"]["air_mm"] = [2] * 6
            else:
                cfg["settings"]["materials"]["epsilon_r"] = [3.8]
            files.append(tmp_path / (prefix + str(i)))
            seal(files[-1], "report", **cfg, metrics=r["metrics"])
        return files

    x, y = study_files(one, "x"), study_files(two, "y")
    assert (
        compare(a, b, rule, tmp_path.parent / (tmp_path.name + "-rank"), x, y)[
            "decision"
        ]
        == "left"
    )
    res = compare(a, a, rule, tmp_path.parent / (tmp_path.name + "-self"), x, x)
    assert (
        res["decision"] == "inconclusive"
        and "Sensitivity intervals overlap" in res["reasons"]
    )
    assert res["delta_magnitude"] == [0, 0]
    with pytest.raises(ValueError, match="Study design"):
        compare(a, b, rule, tmp_path / "bad-study", x, x)
    with pytest.raises(ValueError):
        compare(a, b, rule, tmp_path / "wrong", list(reversed(x)), y)
    for k, v in (
        ("frequencies_hz", [1]),
        ("settings", {**common["settings"], "loads": [{}]}),
        ("status", "exploratory"),
        ("grid_sha256", "other"),
        ("normalization", "other"),
        ("status", "rejected"),
        ("ports", [1]),
        ("reference_ohm", 75),
    ):
        seal(b, "report", **{**common, k: v})
        with pytest.raises(ValueError):
            compare(a, b, rule, tmp_path / "rejected")


def test_bad_json(tmp_path):
    p = tmp_path / "settings"
    for val in ['{"x":1,"x":2}', '{"x":NaN}']:
        p.write_text(val)
        with pytest.raises(ValueError):
            load(p)


def test_lost_bridge(case):
    # Two full traces joined by a continuous neck halfway between Y grid lines.
    strip = sh.union_all(
        [
            sh.box(0, 8.9, 27, 11.1),
            sh.box(33, 8.9, 60, 11.1),
            sh.box(26, 10.08, 34, 10.12),
        ]
    )
    metal = next(m for m in case["geometry"]["metal"] if m["layer"] == 1)
    metal["shape"] = sh.geometry.mapping(strip)
    with pytest.raises(ValueError, match="Disconnected feed on mesh"):
        model(case)


def test_loads(case):
    settings = case["settings"]
    case["geometry"]["pads"] = [
        {"id": f"R.{i}", "layers": [1], "net": "P", "xy_mm": [30 + i, 10]}
        for i in (1, 2)
    ]
    entry = {
        "model": "series",
        "values": {"R": 10},
        "terminals": [{"pad": f"R.{i}", "net": "P"} for i in (1, 2)],
    }
    settings["loads"] = [entry]
    entry["model"] = "open"
    with pytest.raises(ValueError, match="Open pads"):
        model(case)
    entry["values"] = {}
    assert model(case)["exploratory"]
    settings["loads"].append(entry)
    with pytest.raises(ValueError, match="repeated"):
        model(case)
    settings["loads"].pop()
    entry["terminals"][1]["net"] = "N"
    with pytest.raises(ValueError, match="top pad"):
        model(case)


def test_vertical(case):
    settings = case["settings"]
    settings["analysis"]["mode"] = "single"
    settings["mesh"]["boundaries"] = ["MUR"] * 6
    settings["ports"] = [
        {"type": "vertical", "xy_mm": [21, 10], "net": "P", "return": "GND"}
    ]
    assert model(case)["exploratory"]
    settings["ports"][0]["xy_mm"] = [21, 2]
    with pytest.raises(ValueError, match="Floating"):
        model(case)


def test_boundary(case):
    case["settings"]["mesh"]["boundaries"][2] = "PML_8"
    with pytest.raises(ValueError, match="PML"):
        model(case)


def test_view(tmp_path, monkeypatch):
    import base64
    import re

    from easyeda_openems import viewer
    from PIL import Image

    folder = tmp_path / "raw"
    source = folder / "drive-1"
    source.mkdir(parents=True)
    settings = {"field_heights_mm": [0.5], "analysis": {"frequencies_hz": [1e9, 2e9]}}
    meta = {"settings": settings, "grid": [[0, 1, 3], [0, 1]], "ports": [{}]}
    board = {"geometry": {"metal": [], "edge": sh.geometry.mapping(sh.box(0, 0, 3, 1))}}
    run_info = {"results": {"failures": ["bad <sample>"]}}
    monkeypatch.setattr(viewer, "read_run", lambda folder: (run_info, board, meta))
    vectors = np.zeros((2, 3, 3, 2), complex)
    vectors[0, :, 1, 1] = [3, 4j, 0]
    vectors[1, 1, 2, 0] = 10
    for kind in "EH":
        np.save(source / (kind + "0.npy"), vectors)
    out = tmp_path / "page"
    viewer.view(folder, out)
    html = (out / "index.html").read_text()
    assert "<sample>" not in html
    info = json.loads(re.search(r"const data=(.*?), \$=", html)[1])
    assert info["status"] == "REJECTED" and info["scales"]["E"] == 10
    assert info["y"] == [1, 0]
    image = np.frombuffer(base64.b64decode(info["fields"][0]["values"]), dtype="<f4")
    np.testing.assert_equal(image, [0, 5, 0, 0, 0, 0])
    with Image.open(out / "preview.png") as png:
        assert png.getpixel((320, 55)) != png.getpixel((320, 370))


def test_drill_preflight(case, tmp_path):
    from easyeda_openems.solver import preflight

    hole = sh.Point(30, 5).buffer(0.15)
    case["geometry"]["holes"] = [
        {"id": "via", "plated": True, "net": "GND", "shape": sh.geometry.mapping(hole)}
    ]
    case.pop("sha256")
    case.pop("schema")
    path = tmp_path / "case/case.json"
    seal(path, "case", **case)
    check = preflight(path, tmp_path / "preflight")
    assert check["status"] == "blocked" and check["drill_issues"][0]["missing"] == [
        "wall"
    ]
    with pytest.raises(ValueError, match="unresolved drills"):
        run(path, tmp_path / "absent", tmp_path / "run")
    mesh = case["settings"]["mesh"]
    mesh.update(pin_walls=True, max_growth=5)
    assert model(case)["drill_issues"] == []
    mesh["max_cells"] = check["cells"]
    with pytest.raises(ValueError, match="budget"):
        model(case)


def test_missing_bore_and_anchors(case):
    from easyeda_openems.mesh import drill_issues

    hole = {
        "id": "npth",
        "plated": False,
        "net": "",
        "shape": sh.geometry.mapping(sh.Point(30.25, 5.125).buffer(0.05)),
    }
    assert drill_issues([hole], model(case)["grid"], 0.025)[0]["missing"] == ["bore"]
    mesh = case["settings"]["mesh"]
    mesh.update(x_lines_mm=[20, 30.25, 40], y_lines_mm=[5.125], max_growth=3)
    assert not drill_issues([hole], model(case)["grid"], 0.025)
    mesh["x_lines_mm"] = [22, 20]
    with pytest.raises(ValueError, match="increasing"):
        model(case)


def test_yee_fragment_merge_preserves_copper():
    from easyeda_openems.mesh import merge_slivers

    # A virtual vertical split leaves a sliver without a single edge midpoint.
    left = sh.box(0, 0, 0.08, 0.42)
    right = sh.box(0.08, 0, 2, 0.42)
    island = sh.box(2.2, 0, 2.23, 0.04)
    sheet = {
        "kind": "sheet",
        "polygons": [list(p.exterior.coords)[:-1] for p in (left, right, island)],
    }
    unrelated = {
        "kind": "sheet",
        "polygons": [[(2.23, 0), (3, 0), (3, 0.04), (2.23, 0.04)]],
    }
    before = sh.union_all([left, right, island])
    assert merge_slivers([sheet, unrelated], [[0, 1, 2, 3], [0, 1]]) == 1
    assert len(sheet["polygons"]) == 2 and len(unrelated["polygons"]) == 1
    assert sh.union_all([sh.Polygon(p) for p in sheet["polygons"]]).equals(before)
    assert merge_slivers([sheet], [[0, 1, 2, 3], [0, 1]]) == 0


def test_yee_cut_does_not_fill_a_void():
    from easyeda_openems.mesh import merge_slivers

    ring = sh.box(0, 0, 2, 2).difference(sh.box(0.05, 0.3, 0.9, 1.7))
    sheet = {"kind": "sheet", "polygons": list(parts(ring))}
    merge_slivers([sheet], [[0, 1, 2], [0, 1, 2]])
    rebuilt = sh.union_all([sh.Polygon(p) for p in sheet["polygons"]])
    assert rebuilt.equals(ring) and len(rebuilt.interiors) == 1


@pytest.mark.parametrize("reverse", [False, True])
def test_series_load_only_spans_dielectric(case, reverse):
    g = case["geometry"]
    top = next(m for m in g["metal"] if m["layer"] == 1)
    top["shape"] = sh.geometry.mapping(sh.box(0, 8.9, 29.51, 11.1))
    g["metal"].append(
        {**top, "net": "Q", "shape": sh.geometry.mapping(sh.box(30.49, 8.9, 60, 11.1))}
    )
    case["settings"]["ports"][1]["net"] = "Q"
    g["pads"] = [
        {"id": "Z." + net, "net": net, "layers": [1], "xy_mm": [x, 10]}
        for x, net in [(28.5, "P"), (31.5, "Q")]
    ]
    terms = [{"pad": p["id"], "net": p["net"]} for p in g["pads"]]
    if reverse:
        terms.reverse()
    case["settings"]["loads"] = [
        {"model": "series", "terminals": terms, "values": {"L": 2.2e-9}}
    ]
    (load,) = model(case)["loads"]
    assert [load["start"][0], load["stop"][0]] == pytest.approx(
        [30.5, 29.5] if reverse else [29.5, 30.5]
    )
    assert load["values"] == {"L": 2.2e-9}
    case["settings"]["loads"][0]["values"]["R"] = 2.5
    (resolved,) = model(case)["loads"]
    resistor, inductor = resolved["sections"]
    assert resistor["values"] == {"R": 2.5}
    assert inductor["values"] == {"L": 2.2e-9}
    assert resistor["start"] == resolved["start"]
    assert resistor["stop"] == inductor["start"]
    assert inductor["stop"] == resolved["stop"]
    assert resistor["stop"][0] == pytest.approx(30)
    top["shape"] = sh.geometry.mapping(sh.box(0, 8.9, 29.8, 11.1))
    with pytest.raises(ValueError, match="two free edges"):
        model(case)
    top["shape"] = sh.geometry.mapping(sh.box(0, 8.9, 29.51, 11.1))
    g["metal"].append(
        {
            **top,
            "net": "other",
            "shape": sh.geometry.mapping(sh.box(29.55, 9, 30.45, 11)),
        }
    )
    with pytest.raises(ValueError, match="intervening"):
        model(case)


def test_worker_resources(case):
    for invalid in (0, 65, True, 2.5):
        case["settings"]["mesh"]["threads"] = invalid
        with pytest.raises(ValueError, match="threads"):
            model(case)


def test_graded_air_cells(case):
    mesh = case["settings"]["mesh"]
    mesh.pop("air_step_mm")
    mesh.update(air_cells_mm=[[], [], [], [], [], [0.4, 0.6, 1, 2, 3]], max_growth=2)
    original = model(case)
    np.testing.assert_allclose(original["grid"][2][-5:], [1.4, 2, 3, 5, 8])
    mesh["air_cells_mm"][-1][-1] = 1
    with pytest.raises(ValueError, match="margin"):
        model(case)
    mesh["air_cells_mm"][-1] = [0.01, 0.99, 2, 2, 2]
    with pytest.raises(ValueError, match="growth"):
        model(case)
    mesh["air_step_mm"] = 0.5
    with pytest.raises(ValueError, match="six air"):
        model(case)


def test_geometry_keeps_real_islands(case):
    from easyeda_openems.mesh import merge_slivers

    grid = model(case)["grid"]
    disconnected = sh.box(0.02, 0.02, 0.03, 0.03)
    main = sh.box(1, 1, 3, 4)
    pieces = [list(x.exterior.coords)[:-1] for x in [main, disconnected]]
    body = {"kind": "sheet", "polygons": pieces}
    assert merge_slivers([body], grid) == 0
    assert len(body["polygons"]) == 2


def test_concurrent_drives_under_total_budget(case, tmp_path, monkeypatch):
    from easyeda_openems import solver
    from easyeda_openems.artifacts import digest

    settings = case["settings"]
    settings["mesh"]["max_bytes"] = model(case)["estimated_bytes"]
    case["settings_sha256"] = digest(settings)
    del case["sha256"], case["schema"]
    path = tmp_path / "case/case.json"
    seal(path, "case", **case)

    def unexpected(*args):
        pytest.fail("No worker should start")

    monkeypatch.setattr(solver, "worker", unexpected)
    assert solver.preflight(path, tmp_path / "plan")["max_jobs"] == 1
    with pytest.raises(ValueError, match="memory budget"):
        solver.run(path, Path(sys.executable), tmp_path / "run", jobs=2)
    with pytest.raises(ValueError, match="Jobs"):
        solver.run(path, Path(sys.executable), tmp_path / "run", jobs=3)


def test_multiple_drives_stop_on_failure(tmp_path, monkeypatch):
    from easyeda_openems import solver

    launches = []
    stopped = []

    class Child:
        def __init__(self, drive):
            self.drive = drive

        def poll(self):
            return 1 if self.drive == 1 else None

        def kill(self):
            stopped.append(self.drive)

        def wait(self):
            assert self.drive in stopped

    def worker(interpreter, folder, model_path, drive):
        launches.append(drive)
        return Child(drive)

    monkeypatch.setattr(solver, "worker", worker)
    from types import SimpleNamespace

    monkeypatch.setattr(solver, "os", SimpleNamespace(name="nt"))
    with pytest.raises(ValueError, match="Solver exited"):
        solver.execute(None, tmp_path, range(4), 2, 2)
    assert launches == [0, 1] and stopped == [0]


def vertical_line(case):
    cfg = case["settings"]
    cfg["mesh"]["boundaries"] = ["MUR"] * 6
    cfg["ports"] = [
        {"type": "vertical", "xy_mm": [x, 10], "net": "P", "return": "GND"}
        for x in (12, 48)
    ]
    return case["geometry"]


@pytest.mark.parametrize("layer", [1, 2])
def test_vertical_mesh_break(case, layer):
    g = vertical_line(case)
    assert len(model(case)["ports"]) == 2
    metal = next(m for m in g["metal"] if m["layer"] == layer)
    poly = sh.geometry.shape(metal["shape"])
    # Contacts still land on copper but the physical neck misses all planar edges.
    narrow = (poly - sh.box(25, -1, 35, 21)) | sh.box(24, 10.08, 36, 10.12)
    assert isinstance(narrow, sh.Polygon)
    metal["shape"] = sh.geometry.mapping(narrow)
    with pytest.raises(ValueError, match="Disconnected mesh contacts"):
        model(case)


def test_vertical_sampled_short(case):
    g = vertical_line(case)
    strip = next(m for m in g["metal"] if m["layer"] == 1)
    strip["shape"] = sh.geometry.mapping(sh.box(0, 8.9, 49.9, 11.1))
    # Adjacent sampled edges share the node at X=50 despite a physical gap.
    g["metal"].append(
        {**strip, "net": "Q", "shape": sh.geometry.mapping(sh.box(50.1, 9, 57, 11))}
    )
    with pytest.raises(ValueError, match="Mesh bridge"):
        model(case)


def test_vertical_return_through_two_plated_walls(case):
    g = vertical_line(case)
    plane = next(m for m in g["metal"] if m["layer"] == 2)
    ground = sh.geometry.shape(plane["shape"]) - sh.box(29, -1, 31, 21)
    bridge = sh.box(15, 2, 45, 4)
    case["settings"]["materials"]["plating_mm"] = 0.05
    for x in (20, 40):
        bore = sh.Point(x, 3).buffer(0.23)
        bridge -= bore
        ground -= bore
        g["holes"].append(
            {
                "id": str(x),
                "net": "GND",
                "plated": True,
                "shape": sh.geometry.mapping(bore),
            }
        )
    plane["shape"] = sh.geometry.mapping(ground)
    g["metal"].append({**plane, "layer": 1, "shape": sh.geometry.mapping(bridge)})
    assert not model(case)["drill_issues"]
    g["holes"][0]["plated"] = False
    with pytest.raises(ValueError, match="Disconnected mesh contacts on 'GND'"):
        model(case)


def test_asymmetric_saved_copper(tmp_path):
    path, cfg = saved(tmp_path)
    mil = 0.0254
    stream = path.with_suffix(".epcb2")

    def add(kind, ident, **values):
        header = {"type": kind}
        if ident:
            header["id"] = ident
        with stream.open("a") as f:
            f.write(json.dumps(header) + "||" + json.dumps(values) + "|\n")

    add("FILL", "cut", layerId=12, path=[["CIRCLE", 12 / mil, -4 / mil, 1 / mil]])
    add(
        "VIA",
        "through",
        centerX=8 / mil,
        centerY=-5 / mil,
        viaDiameter=0.6 / mil,
        holeDiameter=0.3 / mil,
        viaType="NORMAL",
        netName="GND",
    )
    add(
        "ARC",
        "curve",
        layerId=1,
        netName="GND",
        startX=16 / mil,
        startY=-4 / mil,
        endX=18 / mil,
        endY=-4 / mil,
        width=0.2 / mil,
        angle=180,
    )
    add("COMPONENT", "owner", layerId=2, x=30 / mil, y=-5 / mil, angle=0, locked=False)
    for key, value in [("Designator", "J1"), ("Footprint", "f")]:
        add("ATTR", key, parentId="owner", key=key, value=value)
    for key, pin, net in (("contact", "1", "GND"), ("mount", "2", "")):
        add("PAD_NET", json.dumps(["PAD_NET", "owner", pin, key]), padNet=net)
    add("DOCHEAD", None, docType="FOOTPRINT", uuid="f")
    for key, pin, layer, width in (("contact", "1", 1, 0), ("mount", "2", 12, 1 / mil)):
        add(
            "PAD",
            key,
            num=pin,
            layerId=layer,
            centerX=int(pin) / mil,
            centerY=1 / mil,
            padAngle=0,
            relativeAngle=0,
            padOffsetX=0,
            padOffsetY=0,
            plated=False,
            hole={"holeType": "ROUND", "width": width, "height": width},
            defaultPad={"padType": "ELLIPSE", "width": 1 / mil, "height": 1 / mil},
            specialPad=[],
            topSolderExpansion=0,
            bottomSolderExpansion=0,
        )
    before = inventory(path.parent)
    case = prepare(path, "b", cfg, tmp_path / "case")
    assert inventory(path.parent) == before
    g = case["geometry"]
    pad = next(p for p in g["pads"] if p["id"] == "J1.1")
    assert tuple(pad["layers"]) == (2,)
    assert pad["xy_mm"] == pytest.approx([31, 14])
    assert sorted(h["plated"] for h in g["holes"]) == [False, True]
    edge = sh.geometry.shape(g["edge"])
    assert not edge.covers(sh.Point(12, 16))
    areas = {(m["layer"], m["net"]): sh.geometry.shape(m["shape"]) for m in g["metal"]}
    assert not areas[2, "GND"].covers(sh.Point(32, 14))
    assert not areas[1, "GND"].covers(sh.Point(8, 15))
    assert areas[1, "GND"].covers(sh.Point(8.2, 15))
    assert areas[1, "GND"].covers(sh.Point(16, 16))
    assert sh.get_num_geometries(areas[1, "GND"]) == 2
    assert model(case, True)["layers"] == {1: 1, 2: 0}


@pytest.mark.parametrize("omit", ["thickness", "fill"])
def test_incomplete_saved_board(tmp_path, omit):
    path, cfg = saved(tmp_path)
    stream = path.with_suffix(".epcb2")
    if omit == "thickness":
        stream.write_text(stream.read_text().replace('"thickness":', '"missing":'))
    else:
        with stream.open("a") as f:
            f.write('{"type":"POUR","id":"plane"}||{"layerId":1,"netName":"GND"}|\n')
    with pytest.raises(ValueError):
        prepare(path, "b", cfg, tmp_path / "case")
    assert not (tmp_path / "case").exists()


def test_view_excludes_absorbers_from_peak_and_coordinates(tmp_path, monkeypatch):
    import re

    from easyeda_openems import viewer

    folder = tmp_path / "run"
    source = folder / "drive-1"
    source.mkdir(parents=True)
    settings = {
        "field_heights_mm": [0.5],
        "analysis": {"frequencies_hz": [1e9]},
        "mesh": {"boundaries": ["PML_8", "MUR", "MUR", "PML_8", "PEC", "MUR"]},
    }
    meta = {
        "settings": settings,
        "grid": [list(range(21)), list(range(22))],
        "ports": [{}],
        "exploratory": True,
    }
    board = {
        "geometry": {"metal": [], "edge": sh.geometry.mapping(sh.box(9, 0, 17, 8))}
    }
    monkeypatch.setattr(
        viewer, "read_run", lambda _: ({"results": {"failures": []}}, board, meta)
    )
    raw = np.zeros((1, 3, 21, 22), dtype=complex)
    raw[0, 0, 7, 0] = 100
    raw[0, 0, 9, 14] = 200
    raw[0, 0, 8, 13] = 3j
    for kind in "EH":
        np.save(source / (kind + "0.npy"), raw)
    out = tmp_path / "page"
    viewer.view(folder, out)
    info = json.loads(
        re.search(r"const data=(.*?), \$=", (out / "index.html").read_text())[1]
    )
    assert info["x"] == list(range(8, 21))
    assert info["y"] == list(range(13, -1, -1))
    assert info["scales"] == {"E": 3, "H": 3}
    np.testing.assert_equal(np.load(source / "E0.npy"), raw)


def rf_line(case, pitch=0.2, depth=4):
    vertical_line(case)
    s = case["settings"]
    s["mesh"].update(
        max_growth=3, rf={"nets": ["P"], "pitch_mm": pitch, "depth_cells": depth}
    )
    return s


@pytest.mark.parametrize("reverse", [False, True])
def test_rf_contacts(case, reverse):
    s = rf_line(case)
    g = case["geometry"]
    top = next(m for m in g["metal"] if m["layer"] == 1)
    top["shape"] = sh.geometry.mapping(sh.box(0, 8.9, 29.51, 11.1))
    g["metal"].append(
        {**top, "net": "Q", "shape": sh.geometry.mapping(sh.box(30.49, 8.9, 60, 11.1))}
    )
    s["ports"][0]["xy_mm"] = [12.071, 10]
    s["ports"][1]["net"] = "Q"
    s["mesh"]["rf"]["nets"].append("Q")
    s["mesh"]["y_lines_mm"] = [1.375]
    g["pads"] = [
        {"id": net, "net": net, "layers": [1], "xy_mm": [x, 10]}
        for x, net in [(28.5, "P"), (31.5, "Q")]
    ]
    s["loads"] = [
        {
            "model": "series",
            "terminals": [{"pad": n, "net": n} for n in ("QP" if reverse else "PQ")],
            "values": {"L": 1e-9, "R": 1},
        }
    ]
    for pitch, depth in [(0.2, 4), (0.15, 6)]:
        s["mesh"]["rf"].update(pitch_mm=pitch, depth_cells=depth)
        m = model(case)
        assert m["ports"][0]["stop"][:2] == [12.071, 10]
        assert 1.375 in m["grid"][1]
        assert m["grid"][2][depth] == pytest.approx(1)
        assert m["refinement"]["aligned_edges"][1] >= 1
        r, l = m["loads"][0]["sections"]
        assert r["start"][0] == (30.49 if reverse else 29.51)
        assert r["stop"] == l["start"]
        assert r["stop"][0] == 30
        assert l["stop"][0] == (29.51 if reverse else 30.49)
    top["shape"] = sh.geometry.mapping(sh.box(0, 8.9, 30.49, 11.1))
    with pytest.raises(ValueError, match="free interval"):
        model(case)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("depth_cells", 2),
        ("depth_cells", True),
        ("nets", ["absent"]),
        ("nets", ["P", "P"]),
        ("pitch_mm", 0.3),
        ("pitch_mm", 1e-9),
    ],
)
def test_rf_settings(case, key, value):
    rf_line(case)["mesh"]["rf"][key] = value
    with pytest.raises(ValueError):
        model(case)


def test_rf_reject_msl(case):
    case["settings"]["mesh"]["rf"] = {"nets": ["P"], "pitch_mm": 0.2, "depth_cells": 4}
    with pytest.raises(ValueError, match="vertical"):
        model(case)


def impulse_run(case, folder, pitch, depth, reflection, *, decayed=True):
    """Synthesize probes for a single known real reflection at all frequencies."""
    from easyeda_openems.artifacts import digest, encoded
    from easyeda_openems.results import reduce_run

    s = rf_line(case, pitch, depth)
    s["ports"] = s["ports"][:1]
    s["analysis"]["mode"] = "single"
    drive = folder / "drive-1"
    drive.mkdir(parents=True)
    case["settings_sha256"] = digest(s)
    case = seal(
        folder / "case.json",
        "case",
        **{k: v for k, v in case.items() if k not in ("schema", "sha256")},
    )
    m = model(case)
    (folder / "model.json").write_bytes(encoded(m))
    (drive / "versions.json").write_text("{}")
    (drive / "solver.log").write_text(
        "end-criteria of -50dB reached after 12 timesteps (-52dB)"
        if decayed
        else "step cap"
    )
    (drive / "openEMS_stats.txt").write_text(f"{m['cells']} 1e-12 12")
    t = np.arange(12) * 1e-12
    source = (t == 0).astype(float)
    np.savetxt(drive / "port_ut_1", np.column_stack((t, source * (1 + reflection))))
    np.savetxt(
        drive / "port_it_1", np.column_stack((t, source * (1 - reflection) / 50))
    )
    a = np.full(len(s["analysis"]["frequencies_hz"]), 2e-12)
    np.savez(drive / "waves.npz", a0=a, b0=a * reflection)
    seal(
        folder / "run.json",
        "run",
        case_sha256=case["sha256"],
        exit_codes=[0],
        files=manifest(folder, "run.json"),
        results=reduce_run(folder, m),
    )
    return folder


def test_rf_convergence(case, tmp_path):
    from easyeda_openems.convergence import convergence

    paths = [
        impulse_run(case, tmp_path / str(i), p, 4 + i, r)
        for i, (p, r) in enumerate([(0.23, 0.08), (0.19, 0), (0.15, -0.08)])
    ]
    with pytest.raises(ValueError, match="two refinements"):
        convergence(paths[:2], 0.1, tmp_path / "short")
    with pytest.raises(ValueError, match="finer RF"):
        convergence(paths[::-1], 0.1, tmp_path / "reverse")
    result = convergence(paths, 0.1, tmp_path / "study")
    assert result["status"] == "not_converged"
    assert [pair["peak"] for pair in result["pairs"]] == pytest.approx(
        [0.08, 0.16, 0.08]
    )
    assert verify(tmp_path / "study/convergence.json", "convergence") == result
    paths[2] = impulse_run(case, tmp_path / "fine", 0.15, 6, 0.04)
    assert convergence(paths, 0.1, tmp_path / "pass")["status"] == "within_tolerance"
    (paths[0] / "drive-1/solver.log").write_text("changed")
    with pytest.raises(ValueError, match="artifacts changed"):
        convergence(paths, 0.1, tmp_path / "tamper")


def test_rf_study_rejections(case, tmp_path):
    from easyeda_openems.convergence import convergence

    base = impulse_run(case, tmp_path / "base", 0.23, 4, 0.02)
    failed = impulse_run(case, tmp_path / "failed", 0.2, 5, 0.02, decayed=False)
    with pytest.raises(ValueError, match="Rejected"):
        convergence([base, failed, failed], 0.1, tmp_path / "failed-study")
    case["settings"]["variant"] = "another assembly"
    changed = impulse_run(case, tmp_path / "changed", 0.2, 5, 0.02)
    with pytest.raises(ValueError, match="changed"):
        convergence([base, changed, changed], 0.1, tmp_path / "changed-study")


def test_fixed_contact_sampling(case):
    s = rf_line(case)
    cfg = s["mesh"]["rf"]
    cfg.update(contact_mm=0.1, surface_mm=0.125)
    for pitch, depth in [(0.2, 4), (0.15, 6), (0.09, 7)]:
        cfg.update(pitch_mm=pitch, depth_cells=depth)
        m = model(case)
        x, y, z = m["grid"]
        for line, center, half in [
            (x, 12, 0.1),
            (x, 48, 0.1),
            (y, 10, 0.1),
            (z, m["layers"][1], 0.125),
        ]:
            j = line.index(center)
            assert line[j - 1 : j + 2] == pytest.approx(
                [center - half, center, center + half]
            )
    s["mesh"]["x_lines_mm"] = [12.05]
    with pytest.raises(ValueError, match="contact sampling"):
        model(case)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("surface_mm", 0.5),
        ("contact_mm", 0.26),
        ("surface_mm", False),
        ("contact_mm", 0),
    ],
)
def test_bad_contact_sampling(case, key, value):
    rf_line(case)["mesh"]["rf"][key] = value
    with pytest.raises(ValueError, match="Invalid RF"):
        model(case)


@pytest.mark.parametrize("command", ["geometry", "run"])
def test_solver_selection(tmp_path, monkeypatch, command):
    from easyeda_openems import cli

    monkeypatch.setenv("HOME", str(tmp_path))
    calls = []
    monkeypatch.setattr(cli, "run", lambda case, python, *a, **kw: calls.append(python))
    args = ["easyeda-openems", command, "--case", "case.json", "--out", "out"]
    monkeypatch.setattr(sys, "argv", args)
    root = tmp_path / ".local/share/easyeda-powertoys/managed"
    folder = root / "openems"
    folder.mkdir(parents=True)
    (root / ".powertoys-v1").touch()
    registered = tmp_path / "venv/bin/python"
    (folder / "python.json").write_text(json.dumps(str(registered)))
    with pytest.raises(SystemExit, match="2"):
        cli.main()
    assert not calls
    (folder / ".installed").touch()
    cli.main()
    override = tmp_path / "other"
    monkeypatch.setattr(sys, "argv", [*args, "--python", str(override)])
    cli.main()
    assert calls == [registered, override]
