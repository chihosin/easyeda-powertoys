"""Installed SDK and workflow, including an empty board and a conflicting output."""

import base64
import json
import subprocess


def test_board_3d_cli(manifest, command, tmp_path):
    with (manifest.parent / "a.epcb2").open("a") as src:

        def add(typ, key, **body):
            header = json.dumps({"type": typ, "id": key})
            src.write(f"\n{header}||{json.dumps(body)}|")

        add("CANVAS", "CANVAS", originX=0, originY=0)
        for n, t in [
            (1, "TOP"),
            (2, "BOTTOM"),
            (3, "SILK"),
            (4, "SILK"),
            (5, "MASK"),
            (6, "MASK"),
            (11, "OUTLINE"),
            (360, "SUBSTRATE"),
        ]:
            add(
                "LAYER",
                json.dumps(["LAYER", n]),
                use=True,
                locked=False,
                layerName=f"L{n}",
                layerType=t,
            )
        for i, (n, thick) in enumerate([(5, 0.5), (1, 1), (360, 60), (2, 1), (6, 0.5)]):
            add("LAYER_PHYS", json.dumps(["LAYER_PHYS", n]), zIndex=i, thickness=thick)
        add("POLY", "outline", layerId=11, path=["R", 0, 0, 500, 300, 0, 0], width=1)

    def run(mode, *args, status=0):
        result = subprocess.run(
            [command, mode, *args], capture_output=True, check=False
        )
        assert result.returncode == status, (result.stdout, result.stderr)
        return json.loads(result.stdout)

    cfg = tmp_path / "layers.jsonc"
    run("pcb-layer-step", "--init-config", "--config", cfg)
    out = tmp_path / "fixture"
    args = [manifest, "-o", out, "--config", cfg]
    run("pcb-layer-step", *args, "--layer", "wrong", status=1)
    assert not out.exists()
    info = run("pcb-layer-step", *args, "--layer", "F.Cu", "--outline-only")
    assert info["layer"] == "TOP" and (out / "seed-TOP.step").read_bytes().startswith(
        b"ISO-10303-21;"
    )
    out = tmp_path / "model"
    args = ["--path", manifest, "--out", out]
    run("glb", *args, "--compression", "draco", status=1)
    assert not out.exists()
    info = run("glb", *args, "--html", "--texture-ppi", "254", "--metadata", "minimal")
    data = (out / "seed.glb").read_bytes()
    assert (
        data[:4] == b"glTF"
        and base64.b64encode(data) in (out / "seed.html").read_bytes()
    )
    assert json.loads((out / "seed.json").read_text()) == info
    run("step", *args, status=1)
    assert data == (out / "seed.glb").read_bytes()
    run("step", manifest, "-o", tmp_path / "step", "--step-schema", "ap214")
    assert b"AUTOMOTIVE_DESIGN" in (tmp_path / "step" / "seed.step").read_bytes()
