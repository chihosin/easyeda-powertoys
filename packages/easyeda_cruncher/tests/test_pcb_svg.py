import json
from subprocess import run
from xml.etree.ElementTree import parse


def test_svg_staging_config_and_mirror(manifest, command, tmp_path):
    with (manifest.parent / "a.epcb2").open("a") as src:
        for typ, key, body in [
            (
                "LAYER",
                '["LAYER",11]',
                {
                    "use": True,
                    "locked": False,
                    "layerType": "OUTLINE",
                    "layerName": "edge",
                },
            ),
            (
                "POLY",
                "edge",
                {"layerId": 11, "path": ["R", 0, 0, 1000, 500, 0, 0], "width": 1},
            ),
        ]:
            header = json.dumps({"type": typ, "id": key})
            src.write(f"\n{header}||{json.dumps(body)}|")
    cfg = tmp_path / "test.jsonc"
    cfg.write_text("""{ // select an outline
        "global":{"canvas":{"margin_mm":0},"styles":{"BOARD_OUTLINE":{"color":"#112233"}}},
        "views":[{"name":"inspection","mirror":true,"layers":["BOARD_OUTLINE"]}]
    }""")
    out = tmp_path / "picture"

    def call(*args):
        return run(
            [command, "pcb-svg", manifest, "--config", cfg, "-o", out, *args],
            check=False,
            capture_output=True,
        )

    assert call("--layers", "TOP").returncode == 1 and not out.exists()
    result = call(
        "--pcb-views",
        "inspection,layers",
        "--pcb-layers",
        "BOARD_OUTLINE",
        "--pcb-svg-scale",
        "1",
        "--size-unit",
        "mm",
    )
    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout)["files"] == [
        "layers/BOARD_OUTLINE.svg",
        "views/inspection.svg",
    ]
    file = out / "views/inspection.svg"
    assert parse(file).getroot().attrib["width"] == "25.4mm"
    original = file.read_text()
    assert "#112233" in original and "matrix(-1 0 0 1 25.4 0)" in original
    assert call().returncode == 1 and file.read_text() == original
