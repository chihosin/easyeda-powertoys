import json
from xml.etree.ElementTree import parse

from test_cli import run


def test_fab_drawings_and_fixture(command, fab_board, tmp_path):
    out = tmp_path / "batch"
    args = (
        "fab",
        fab_board,
        "--virtual-layers",
        "PIN1_TOP,PIN1_BOTTOM",
        "--ipc2581",
        "--micro-step",
        "-o",
        out,
    )
    report = json.loads(run(command, *args))
    assert report["virtual_layers"] == {"PIN1_TOP": 1, "PIN1_BOTTOM": 0}
    assert report["micro_step"]["layer"] == "TOP"
    assert "gerbers/seed__PIN1_BOTTOM.gbr" not in report["files"]
    film = (out / "gerbers/seed__PIN1_TOP.gbr").read_text()
    assert "%TF.FileFunction,Other,PIN1_TOP*%" in film and "D01*" in film
    xml = parse(out / "ipc2581/seed.cvg")
    assert (
        xml.find(
            ".//{*}Layer[@name='PIN1_TOP'][@layerFunction='DOCUMENT'][@side='TOP']"
        )
        is not None
    )
    assert (
        xml.find(".//{*}LayerFeature[@layerRef='PIN1_TOP']/{*}Set/{*}Features")
        is not None
    )
    step = out / "step/seed__micro.step"
    text = step.read_text()
    assert text.startswith("ISO-10303-21;") and "FACETED_BREP(" in text
    assert "PRODUCT('TOP'" in text and "PRODUCT('PTH'" in text
    assert text.rstrip().endswith("END-ISO-10303-21;")
    run(command, *args, "--verify")
    step.write_bytes(b"{}")
    run(command, *args, "--verify", status=1)
    run(command, *args, status=1)
    assert step.read_bytes() == b"{}"


def test_fab_template_selection_and_refusal(command, fab_board, tmp_path):
    cfg = tmp_path / "fab.jsonc"
    init = ("fab", "--init-config", "--config", cfg)
    data = json.loads(run(command, *init))
    assert json.loads(cfg.read_bytes()) == data
    run(command, *init, status=1)
    assert json.loads(cfg.read_bytes()) == data
    blocked = fab_board.parent / "fab.jsonc"
    run(command, "fab", "--init-config", "--config", blocked, status=1)
    assert not blocked.exists()
    data["gerbers"]["virtual_layers"] = ["PIN1_TOP"]
    data["micro_step"].update(enabled=True, layers=["BOTTOM"], include_drills=False)
    cfg.write_text(json.dumps(data))
    dest = tmp_path / "selected"
    args = ("fab", fab_board, "--config", cfg, "-o", dest)
    result = json.loads(run(command, *args, "--no-virtual-layers"))
    assert result["micro_step"]["layer"] == "BOTTOM" and "virtual_layers" not in result
    assert "PRODUCT('PTH'" not in (dest / "step/seed__micro.step").read_text()
    result = json.loads(run(command, *args, "--dry-run"))
    assert "gerbers/seed__PIN1_TOP.gbr" in result["files"]
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"name": "noJack", "parts": {"J1": {"fit": "dnp"}}}))
    omitted = json.loads(run(command, *args, "--dry-run", "--plan", plan))
    assert omitted["virtual_layers"] == {"PIN1_TOP": 0}
    bad = tmp_path / "bad"
    for keys in ("NONE", "PIN1_TOP,PIN1_TOP"):
        run(command, "fab", fab_board, "-o", bad, "--virtual-layers", keys, status=1)
    data["micro_step"]["layers"] = ["bad"]
    cfg.write_text(json.dumps(data))
    run(command, "fab", fab_board, "--config", cfg, "-o", bad, status=1)
    assert not bad.exists()


def test_fab_examples_keep_complete_artifact(command, fab_board, tmp_path):
    pcb = fab_board.parent / "a.epcb2"
    marker = '{"type": "CANVAS"'
    text = pcb.read_text()
    images = "".join(
        json.dumps({"type": "IMAGE", "id": key}) + '||{"layerId":1}|\n'
        for key in ["a1", "a2"]
    )
    pcb.write_text(text.replace(marker, images + marker))
    dest = tmp_path / "diagnostic"
    args = ("fab", fab_board, "--diagnostic", "-o", dest)
    run(command, *args, "--micro-step", status=1)
    assert not dest.exists()
    result = json.loads(run(command, *args, "--examples", "1"))
    assert len(result["diagnostics"]) == 1 and result["diagnostic_counts"] == {
        "unsupported IMAGE": 2
    }
    assert (
        len(json.loads((dest / "seed.fab-report.json").read_text())["diagnostics"]) == 2
    )
    assert (
        json.loads(run(command, *args, "--verify", "--examples", "0"))["diagnostics"]
        == []
    )


def test_collapsed_paste_reports_pad_on_selected_layer(command, fab_board):
    pcb = fab_board.parent / "a.epcb2"
    text = pcb.read_text()
    marker = '{"type": "COMPONENT"'
    extra = (
        '{"type":"LAYER","id":"[\\"LAYER\\",7]"}||{"layerId":7,"layerType":"TOP_PASTE_MASK","use":true}|\n'
        '{"type":"PAD","id":"testpad"}||{"layerId":1,"centerX":100,"centerY":-100,'
        '"padAngle":0,"hole":null,"plated":false,"specialPad":[],"topPasteExpansion":-19.685039,'
        '"defaultPad":{"padType":"ROUND","width":39.370079,"height":39.370079}}|\n'
    )
    pcb.write_text(text.replace(marker, extra + marker))
    args = ("fab", fab_board, "--diagnostic", "--dry-run", "--layers")
    error = run(command, *args, "TOP_PASTE_MASK", status=1).decode()
    assert "TOP_PASTE_MASK" in error and "testpad" in error
    assert "2.54, -2.54" in error and "2.54e-08" in error
    assert "expansion" in error
    run(command, *args, "BOARD_OUTLINE")
