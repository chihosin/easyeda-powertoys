"""Explicit installed workflow versus native release tests. Run with ECR_NATIVE set."""

import hashlib
import json
import os
import struct
import subprocess
from collections import Counter
from pathlib import Path
from xml.etree.ElementTree import parse

import pytest
from test_cli import run
from test_toon import _seed


@pytest.fixture
def native():
    path = Path(os.environ["ECR_NATIVE"])
    assert path.is_absolute() and path.is_file()
    return path


def test_console_options(command, native, manifest):
    for exe in (command, native):
        inspect = ("native-index", "--path", manifest)
        baseline = run(exe, *inspect)
        assert run(exe, "--quiet", "--no-color", *inspect) == baseline
        for level in [("--verbose",), ("--log-level", "debug")]:
            result = subprocess.run(
                [exe, *level, *inspect],
                env={"PATH": ""},
                check=False,
                capture_output=True,
                timeout=15,
            )
            assert result.returncode == 0 and result.stdout == baseline
            assert b"native-index" in result.stderr and b"\x1b" not in result.stderr
        for args in [("--quiet", "--verbose"), ("--log-level", "invalid")]:
            result = subprocess.run(
                [exe, *args, "version"], capture_output=True, check=False
            )
            assert result.returncode == 2 and not result.stdout


def test_alias_and_shared_projection_cache(command, native, tmp_path, manifest):
    pcb = _seed(manifest)
    before = pcb.read_bytes()
    obj = tmp_path / "part.obj"
    obj.write_text(
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nf 1 3 2\nf 1 2 4\nf 1 4 3\nf 2 3 4\n"
    )
    models = tmp_path / "map.json"
    models.write_text(
        json.dumps(
            {
                "my-part": {
                    "file": obj.name,
                    "sha256": hashlib.sha256(obj.read_bytes()).hexdigest(),
                }
            }
        )
    )
    for first, second in [(command, native), (native, command)]:
        cache = tmp_path / first.name
        for exe, expected in [(first, "miss"), (second, "hit")]:
            out = tmp_path / (first.name + expected)
            result = json.loads(
                run(
                    exe,
                    "toon",
                    manifest,
                    "-o",
                    out,
                    "--assembly",
                    "--models",
                    models,
                    "--require-models",
                    "--cache-dir",
                    cache,
                )
            )
            assert [entry["status"] for entry in result["runs"][0]["cache"]] == [
                expected
            ] * 2
            assert set(result["files"]) == {"views/top.svg", "views/bottom.svg"}
            for name in result["files"]:
                parse(out / name)
                if expected == "hit":
                    assert (out / name).read_bytes() == (
                        tmp_path / (first.name + "miss") / name
                    ).read_bytes()
    for exe in (command, native):
        dest = tmp_path / ("layers-" + exe.name)
        args = ("virtual-doc", "--path", manifest, "--layers", "all", "-o", dest)
        run(exe, *args)
        original = {p.name: p.read_bytes() for p in dest.rglob("*.svg")}
        assert len(original) == 17
        run(exe, *args, status=1)
        assert {p.name: p.read_bytes() for p in dest.rglob("*.svg")} == original
    assert pcb.read_bytes() == before


def test_encoded_glb_solids(command, native, tmp_path, manifest):
    _seed(manifest)
    for exe in (command, native):
        dest = tmp_path / exe.name
        args = (manifest, "-o", dest, "--surface-mode", "geometry")
        run(exe, "glb", *args, "--compression", "draco", status=1)
        assert not dest.exists()
        run(exe, "glb", *args)
        raw = (dest / "seed.glb").read_bytes()
        magic, version, size, length, tag = struct.unpack_from("<4sIII4s", raw)
        assert (magic, version, size, tag) == (b"glTF", 2, len(raw), b"JSON")
        doc = json.loads(raw[20 : 20 + length])
        binary = memoryview(raw)[28 + length :]
        assert any(m["name"] == "Board" for m in doc["meshes"])
        for mesh in doc["meshes"]:
            edges = Counter()
            for primitive in mesh["primitives"]:
                acc = doc["accessors"][primitive["attributes"]["POSITION"]]
                view = doc["bufferViews"][acc["bufferView"]]
                offset = view.get("byteOffset", 0)
                assert acc["type"] == "VEC3" and acc["componentType"] == 5126
                assert view["byteLength"] == acc["count"] * 12
                for t in struct.iter_unpack(
                    "<9f", binary[offset : offset + view["byteLength"]]
                ):
                    a, b, c = t[:3], t[3:6], t[6:]
                    x, y, z = (b[i] - a[i] for i in range(3))
                    u, v, w = (c[i] - a[i] for i in range(3))
                    assert any((y * w - z * v, z * u - x * w, x * v - y * u))
                    edges.update(((a, b), (b, c), (c, a)))
            assert edges and all(n == edges[b, a] == 1 for (a, b), n in edges.items())


def test_shared_assembly_template(command, native, tmp_path, manifest):
    _seed(manifest)
    templates = []
    for exe in (command, native):
        for kind in ("bom", "pnp", "jlc"):
            path = tmp_path / f"{exe.name}-{kind}.config"
            run(exe, kind, "--write-config", path)
            text = path.read_bytes()
            templates.append(json.loads(text))
            run(exe, kind, "--write-config", path, status=1)
            assert path.read_bytes() == text
        blocked = manifest.parent / "inside.config"
        run(exe, "pnp", "--path", manifest, "--write-config", blocked, status=1)
        assert not blocked.exists()
        out = tmp_path / exe.name
        cfg = out.with_suffix(".config")
        run(
            exe,
            "pnp",
            "--path",
            manifest,
            "--write-config",
            cfg,
            "--format",
            "csv",
            "-o",
            out,
        )
        assert list(out.rglob("*.csv")) and json.loads(cfg.read_bytes()) == templates[0]
    assert all(
        v == templates[0] and v["schema"] == "easyeda.assembly.v1" for v in templates
    )


def test_roundrect_pad_corner_diameter(command, native, tmp_path, fab_board):
    from math import pi

    from easyeda_powertoys.artwork import gerber_geometry
    from gerbonara import GerberFile

    pcb = fab_board.parent / "a.epcb2"
    rows = pcb.read_text().splitlines()
    head, raw = rows[-1][:-1].split("||")
    pad = json.loads(raw)
    pad["defaultPad"] = {"padType": "RECT", "width": 24, "height": 12, "radius": 15}
    pad["hole"].update(width=4, height=4)
    rows[-1] = head + "||" + json.dumps(pad) + "|"
    pcb.write_text("\n".join(rows) + "\n")
    for exe in (command, native):
        target = tmp_path / exe.name
        run(exe, "fab", "--path", fab_board, "--no-drill", "-o", target)
        film = GerberFile.open(target / "gerbers/seed.GTL")
        area = gerber_geometry(film, arc_error=0.00001).area
        assert area == pytest.approx(
            (24 * 12 - (4 - pi) * 0.9**2) * 0.0254**2, abs=0.000002
        )


def test_film_switches(command, native, tmp_path, fab_board):
    for exe in (command, native):
        target = tmp_path / exe.name
        args = ("fab", "--path", fab_board, "-o", target, "--dry-run")
        if exe == command:
            run(exe, *args, "--no-gerbers", status=1)
            flags = ("--gerbers", "--no-gerbers")
        else:
            drill = json.loads(run(exe, *args, "--no-gerbers"))
            assert len(drill["files"]) == 1 and all(
                k.endswith(".drl") for k in drill["files"]
            )
            flags = ("--no-gerbers", "--no-drill")
        out = json.loads(run(exe, *args, *flags, "--ipc2581"))
        assert len(out["files"]) == 1 and next(iter(out["files"])).endswith(".cvg")
        assert not target.exists()
