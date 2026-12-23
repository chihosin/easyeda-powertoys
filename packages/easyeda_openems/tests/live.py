"""Opt-in installed CLI checks. Run from a solver-free environment with scikit-rf."""

import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import numpy as np
import skrf


def invoke(*args):
    data = subprocess.check_output(["easyeda-openems", *args], text=True)
    return json.loads(data)


def reference(root, interpreter):
    folder = root / "manual"
    folder.mkdir()
    with (root / "reference.log").open("wb") as log:
        subprocess.run(
            [
                interpreter,
                "-IB",
                Path(__file__).resolve().with_name("reference.py"),
                folder,
            ],
            cwd=folder,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=600,
        )
    assert "end-criteria of -50.00dB reached" in (root / "reference.log").read_text()


def compare_line(root, case, output, interpreter):
    directory = root / "geometry"
    invoke(
        "geometry",
        "--case",
        case / "case.json",
        "--python",
        interpreter,
        "--out",
        directory,
    )
    base = root / "manual"

    def primitives(folder):
        return len(
            ElementTree.parse(folder / "geometry.xml").findall(".//Primitives/*")
        )

    assert primitives(base) == 3 and 0 < primitives(directory) <= 2 * primitives(base)

    def stats(folder):
        return np.loadtxt(folder / "openEMS_stats.txt", comments="%")[:3]

    direct = stats(base)
    imported = stats(output / "drive-1")
    assert imported[0] <= 1.25 * direct[0] and abs(imported[1] / direct[1] - 1) < 1e-6
    expected = np.load(base / "waves.npy", allow_pickle=False)
    with np.load(output / "drive-1/waves.npz", allow_pickle=False) as f:
        measured = np.array([[f[f"a{i}"], f[f"b{i}"]] for i in range(2)])
    peak = np.max(abs(expected[0, 0]))
    assert np.max(abs(measured - expected)) / peak < 0.005
    print(
        "Reference and imported cells, time step and iterations",
        direct,
        imported,
        flush=True,
    )


def insert_rl(fixture):
    """Add an isolated two-pad footprint between the two halves of the line."""
    path = fixture / "source/line.epcb2"
    mil = 0.0254
    records = [line[:-1].split("||") for line in path.read_text().splitlines()]
    rows = [(json.loads(h), json.loads(body)) for h, body in records]

    def add(kind, ident, **values):
        h = {"type": kind}
        if ident:
            h["id"] = ident
        rows.append((h, values))

    strip = next(r for h, r in rows if h["type"] == "LINE" and r["netName"] == "P")
    add("NET", json.dumps(["NET", "Q"]), retLine=True)
    add("LINE", "right", **{**strip, "netName": "Q", "startX": 31.6 / mil})
    strip["endX"] = 28.4 / mil
    add("COMPONENT", "c", layerId=1, x=30 / mil, y=-10 / mil, angle=0, locked=False)
    for key, value in [("Designator", "Z1"), ("Footprint", "f")]:
        add("ATTR", key, parentId="c", key=key, value=value)
    for pin, net in [("1", "P"), ("2", "Q")]:
        add("PAD_NET", json.dumps(["PAD_NET", "c", pin, pin]), padNet=net)
    add("DOCHEAD", None, docType="FOOTPRINT", uuid="f")
    for pin, offset in [("1", -0.99), ("2", 0.99)]:
        add(
            "PAD",
            pin,
            num=pin,
            layerId=1,
            centerX=offset / mil,
            centerY=0,
            padAngle=0,
            padOffsetX=0,
            padOffsetY=0,
            plated=False,
            hole={"width": 0},
            defaultPad={"padType": "RECT", "width": 1 / mil, "height": 2.2 / mil},
            specialPad=[],
            topSolderExpansion=0,
            bottomSolderExpansion=0,
        )
    path.write_text(
        "".join(json.dumps(h) + "||" + json.dumps(b) + "|\n" for h, b in rows)
    )


def check(root, interpreter, name):
    fixture = root / name
    case, output, report = (
        root / (name + suffix) for suffix in ("-case", "-run", "-report")
    )
    four = name == "pair"
    invoke("coupon", "--out", fixture, *(["--pair"] if four else []))
    settings = fixture / "settings.json"
    config = json.loads(settings.read_text())
    if name == "rl":
        insert_rl(fixture)
        config["ports"][1]["net"] = "Q"
        config["loads"] = [
            {
                "model": "series",
                "terminals": [{"pad": "Z1.1", "net": "P"}, {"pad": "Z1.2", "net": "Q"}],
                "values": {"R": 1.62, "L": 4.3e-9},
            }
        ]
    if name == "cap":
        config["analysis"]["steps"] = 2200
    if name != "line":
        config["field_heights_mm"] = []
    settings.write_text(json.dumps(config))
    invoke(
        "prepare",
        "--path",
        fixture / "source/line.eprj3",
        "--board",
        "b",
        "--settings",
        settings,
        "--out",
        case,
    )
    check_result = invoke(
        "preflight", "--case", case / "case.json", "--out", root / (name + "-grid")
    )
    assert check_result["status"] == "ready" and check_result["cells"] == 176418
    invoke(
        "run",
        "--case",
        case / "case.json",
        "--python",
        interpreter,
        "--out",
        output,
        "--jobs",
        "2" if four else "1",
    )
    status = invoke("report", "--run", output, "--out", report)
    print(name, status, flush=True)
    n = 4 if four else 2
    assert len(list(output.glob("drive-*/model.xml"))) == n
    if name == "cap":
        assert status["status"] == "rejected" and not list(report.glob("*.s*p"))
        assert any("step cap" in reason for reason in status["failures"])
        return
    assert status["status"] == ("exploratory" if name == "rl" else "screened")
    data = json.loads((report / "report.json").read_text())
    network = skrf.Network(str(report / f"network.s{n}p"))
    np.testing.assert_equal(network.f, config["analysis"]["frequencies_hz"])
    np.testing.assert_equal(network.z0, 50)

    def metric(key):
        return np.asarray(data["metrics"][key]) @ [1, 1j]

    for i in range(n):
        for j in range(n):
            np.testing.assert_allclose(
                network.s[:, i, j], metric(f"S{i + 1}{j + 1}"), atol=1e-12
            )
    if name == "rl":
        sections = data["resolved_loads"][0]["sections"]
        assert len(sections) == 2 and sections[0]["stop"] == sections[1]["start"]
        z = 1.62 + 2j * np.pi * network.f * 4.3e-9
        for key, value in [("S11", z / (100 + z)), ("S21", 100 / (100 + z))]:
            error = np.max(abs(abs(metric(key)) - abs(value)))
            print("RL magnitude error", key, error)
            assert error < 0.08
    elif four:
        network.se2gmm(2)
        for key, i in (("Sdd11", 0), ("Sdd21", 1), ("Scd21", 3)):
            np.testing.assert_allclose(network.s[:, i, 0], metric(key), atol=1e-12)
        assert np.max(abs(metric("Scd21"))) < 0.04
    else:
        compare_line(root, case, output, interpreter)
        delay = -np.diff(np.unwrap(np.angle(network.s[:, 1, 0]))) / (
            2 * np.pi * np.diff(network.f)
        )
        assert abs(delay.mean() * 1e12 - 169) < 15
        assert abs(data["checks"][0]["line_ohm"][4][0] - 50) < 6
        invoke("view", "--run", output, "--out", root / "fields")
        assert (root / "fields/preview.png").stat().st_size > 0
        geometry = json.loads((case / "case.json").read_text())["geometry"]
        payload = len(json.dumps(geometry, separators=(",", ":")).encode())
        payload += sum(
            np.load(f, mmap_mode="r", allow_pickle=False).nbytes
            for f in (output / "drive-1").glob("*.npy")
        )
        assert (root / "fields/index.html").stat().st_size <= 2 * payload + 512 * 1024


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        reference(Path(folder), args.python)
        for name in ("line", "pair", "cap", "rl"):
            check(Path(folder), args.python, name)
