import json
from xml.etree.ElementTree import parse

from test_cli import run


def test_virtual_layers_and_cleanup_refusals(command, manifest, tmp_path):
    def atom(kind, uid, **body):
        return json.dumps({"type": kind, "id": uid}) + "||" + json.dumps(body) + "|"

    rows = [atom("CANVAS", "CANVAS", originX=0, originY=0)]
    for n in [1, 2, 9, 10, 11]:
        rows.append(
            atom(
                "LAYER",
                json.dumps(["LAYER", n]),
                use=True,
                locked=False,
                layerType="test",
                layerName=str(n),
            )
        )
    rows.extend(
        [
            atom(
                "POLY", "outline", layerId=11, path=["R", 0, 0, 300, 100, 0, 0], width=1
            ),
            atom("POLY", "hole", layerId=11, path=["CIRCLE", 24, -48, 12], width=1),
            atom("COMPONENT", "c", x=100, y=-60, angle=37, layerId=2, locked=False),
            atom("ATTR", "a", parentId="c", key="Footprint", value="F"),
            atom("ATTR", "b", parentId="c", key="Designator", value="R8"),
            atom("PAD_NET", '["PAD_NET","c","1","p"]', padNet="n"),
            atom("PAD_NET", '["PAD_NET","c","2","q"]', padNet="n"),
            atom("DOCHEAD", "H", docType="FOOTPRINT", uuid="F"),
            atom("META", "M", title="R"),
        ]
    )
    for key, pin, x in [("p", "1", 10), ("q", "2", -10)]:
        rows.append(
            atom(
                "PAD",
                key,
                layerId=1,
                centerX=x,
                centerY=0,
                num=pin,
                padAngle=0,
                plated=False,
                hole=None,
                specialPad=[],
                defaultPad={"padType": "RECT", "width": 9, "height": 11},
            )
        )
    file = manifest.parent / "a.epcb2"
    with file.open("a") as handle:
        handle.write("\n" + "\n".join(rows))
    before = file.read_bytes()
    dest = tmp_path / "artwork"
    args = ["vdoc", "--path", manifest, "-o", dest, "--layers"]
    run(command, *args, "PIN1_BOTTOM,PIN1_BOTTOM", status=1)
    run(command, *args, "TOP", status=1)
    run(command, *args, "all", "--write-board", status=1)
    assert not dest.exists()
    run(command, *args, "all")
    report = json.loads((dest / "vdoc.json").read_bytes())
    assert len(report["layers"]) == len(list((dest / "layers").glob("*.svg"))) == 17
    assert report["layers"]["RESISTORS_BOTTOM"] == 1
    assert report["layers"]["PIN1_TOP"] == 0
    assert report["layers"]["CUTOUTS"] == 1
    assert (
        'data-label="R8"'
        in (dest / "layers/ASSEMBLY_DESIGNATORS_BOTTOM.svg").read_text()
    )
    for svg in (dest / "layers").glob("*.svg"):
        parse(svg)
    run(command, *args, "all", status=1)
    run(
        command,
        "pcb",
        "clean",
        "--path",
        manifest,
        "--receipt",
        dest / "vdoc.json",
        status=1,
    )
    assert file.read_bytes() == before

    cfg = tmp_path / "virtual.jsonc"
    init = ["virtual-doc", manifest, "--config", cfg, "--init-config"]
    run(command, *init)
    template = cfg.read_bytes()
    run(command, *init, status=1)
    assert cfg.read_bytes() == template
    run(
        command,
        "vdoc",
        manifest,
        "--config",
        manifest.parent / "vdoc.jsonc",
        "--init-config",
        status=1,
    )
    assert not (manifest.parent / "vdoc.jsonc").exists()
    preview = [
        "vdoc",
        manifest,
        "--doc",
        "a.epcb2",
        "--dry-run",
        "--json",
        "--config",
        cfg,
    ]
    result = json.loads(run(command, *preview, "--fab-only"))
    assert result["layers"] == {
        "ASSEMBLY_OUTLINES_TOP": 0,
        "ASSEMBLY_OUTLINES_BOTTOM": 1,
    }
    cfg.write_text('// Only these layers\n{"layers":["DIODES_BOTTOM","PIN1_BOTTOM"]}')
    selected = [*preview, "--filter", "R*", "--ref", "D1", "--pin1-pad", "2"]
    result = json.loads(run(command, *selected))
    assert result["layers"]["DIODES_BOTTOM"] == 0
    assert "R8: unresolved terminals or polarity" in result["diagnostics"]
    result = json.loads(
        run(command, *selected, "--anode-pad", "1", "-o", tmp_path / "preview")
    )
    assert result["dry_run"] and not (tmp_path / "preview").exists()
    assert result["sources"] == {"DIODES_BOTTOM": ["R8"], "PIN1_BOTTOM": ["R8/q"]}
    for bad in (
        ["--cathode-pad", "3"],
        ["--positive-pad", "1"],
        ["--anode-pad", "1", "--cathode-pad", "1"],
    ):
        run(command, *selected, *bad, status=1)
    run(command, *preview, "--filter", "nomatch", status=1)
    run(command, *preview, "--variant", "unknown", status=1)
    cfg.write_text('{"layers":["BAD"]}')
    run(command, *preview, status=1)
    assert file.read_bytes() == before
